import Foundation
import Logging
import MySQLNIO
import NIO

/// ESP32 的同一个设备主题会先发多路传感器读数，再发一条整机指标。
struct EnvironmentMessage {
    enum Kind: String { case state, metrics }
    enum MappingError: Error {
        case invalidReading, missingDeviceIdentifier, invalidResetReason
        case unknownLocationOrSensor, unknownOrAmbiguousDevice
    }

    private let kind: Kind
    private let location: String
    private let device: String
    private let json: JSON
    private let createdAt: String
    private let originalTime: String

    init?(topic: String, payload: String) {
        let path = topic.split(separator: "/", omittingEmptySubsequences: false)
        let json = JSON(parseJSON: payload)
        guard path.count == 5, path[0] == "home", path[2] == "env",
              !path[1].isEmpty, !path[3].isEmpty, let kind = Kind(rawValue: String(path[4])),
              let iso = json["created_at"].string ?? json["createdAt"].string,
              iso.count <= 33, let timestamp = iso8601ToMySQLTimestamp3(iso) else { return nil }
        self.kind = kind
        self.location = String(path[1])
        self.device = String(path[3])
        self.json = json
        self.createdAt = timestamp
        self.originalTime = iso
    }

    private func text(_ keys: [String]) -> String? {
        for key in keys {
            let field = json[key]
            if field.type == .string || field.type == .number {
                return field.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            }
        }
        return nil
    }

    private func number(_ keys: [String]) -> MySQLData {
        guard let raw = text(keys), let value = Double(raw), value.isFinite else { return .null }
        return MySQLData(double: value)
    }

    func save(on connection: MySQLConnection, logger: Logger) -> EventLoopFuture<Void> {
        switch kind {
        case .state: return saveReading(on: connection, logger: logger)
        case .metrics: return saveMetrics(on: connection, logger: logger)
        }
    }

    // INSERT ... WHERE NOT EXISTS 去重时也会返回成功，用本次执行的影响行数判断。
    private func insert(_ sql: String, _ params: [MySQLData], on connection: MySQLConnection,
                        logger: Logger, destination: String) -> EventLoopFuture<Void> {
        connection.query(sql, params, onRow: { _ in }, onMetadata: { result in
            let action = result.affectedRows == 0 ? "跳过重复采样" : "环境数据已写入"
            logger.info("\(action) \(destination) utc=\(createdAt)")
        })
    }

    private func saveReading(on connection: MySQLConnection, logger: Logger) -> EventLoopFuture<Void> {
        let fields = [
            ["temperature", "temp"], ["humidity", "humi", "hum"], ["illuminance", "lux", "light"],
            ["pm25", "pm_25"], ["co2"], ["hcho", "formaldehyde"], ["tvoc"], ["pressure"],
            ["smoke_gas", "smokeGas", "smoke", "gas"]
        ]
        let measurements = fields.map(number)
        guard let id = text(["sensor_id", "sensorId"]).flatMap(Int.init), id > 0,
              measurements.contains(where: { $0.buffer != nil }) else {
            return connection.eventLoop.makeFailedFuture(MappingError.invalidReading)
        }
        // 设备主题的末段不是传感器编号。用 0.3 已有的注册信息解析外键。
        let lookup = """
        SELECT root.id AS root_id, room.id AS room_id, st.id AS type_id
        FROM location root
        JOIN location room ON room.parent_id = root.id
        JOIN sensor s ON s.id = ?
        JOIN sensor_type st ON st.id = s.type
        WHERE root.code = 'home' AND room.code = ?
          AND (? = '' OR st.code = ? OR st.name = ? OR CAST(st.id AS CHAR) = ?)
        """
        let type = MySQLData(string: text(["sensor_type", "sensorType", "type"]) ?? "")
        let sensor = MySQLData(int: id)
        let bindings = [sensor, MySQLData(string: location), type, type, type, type]
        return connection.query(lookup, bindings).flatMap { rows in
            guard let row = rows.first, let root = row.column("root_id")?.int,
                  let room = row.column("room_id")?.int, let typeID = row.column("type_id")?.int else {
                return connection.eventLoop.makeFailedFuture(MappingError.unknownLocationOrSensor)
            }

            // 列名全部来自固定列表。重订阅时避免重复插入同一采样。
            let columns = fields.map { $0[0] }.joined(separator: ", ")
            let placeholders = fields.map { _ in "?" }.joined(separator: ", ")
            let insert = """
            INSERT INTO environment_readings
                (location_root_id, location_id, sensor_id, sensor_type, \(columns),
                 created_at, created_at_iso, received_at)
            SELECT ?, ?, ?, ?, \(placeholders), ?, ?, UTC_TIMESTAMP(6) FROM DUAL
            WHERE NOT EXISTS (
                SELECT 1 FROM environment_readings
                WHERE location_id = ? AND sensor_id = ? AND created_at = ?
            )
            """
            let time = MySQLData(string: createdAt)
            let roomID = MySQLData(int: room)
            var params = [MySQLData(int: root), roomID, sensor, MySQLData(int: typeID)]
            params += measurements
            params += [time, MySQLData(string: originalTime), roomID, sensor, time]
            return self.insert(insert, params, on: connection, logger: logger,
                               destination: "environment_readings location_id=\(room) sensor_id=\(id) sensor_type=\(typeID)")
        }
    }

    private func saveMetrics(on connection: MySQLConnection, logger: Logger) -> EventLoopFuture<Void> {
        let uid = text(["unique_id", "uniqueId"]) ?? ""
        let key: MySQLData
        if !uid.isEmpty {
            key = MySQLData(string: uid)
        } else if let numericID = Int(device), numericID > 0 {
            key = MySQLData(int: numericID)
        } else {
            return connection.eventLoop.makeFailedFuture(MappingError.missingDeviceIdentifier)
        }
        guard let reset = text(["reset_reason"]).flatMap(Int.init) else {
            return connection.eventLoop.makeFailedFuture(MappingError.invalidResetReason)
        }
        // ESP32 主题通常只带唯一标识的后六位，不能用后缀模糊匹配。
        let lookup = """
        SELECT root.id AS root_id, room.id AS room_id, d.id AS device_id
        FROM location root
        JOIN location room ON room.parent_id = root.id
        JOIN edge_device d ON d.location_id = room.id
        WHERE root.code = 'home' AND room.code = ? AND \(uid.isEmpty ? "d.id" : "d.unique_id") = ?
        LIMIT 2
        """
        return connection.query(lookup, [MySQLData(string: location), key]).flatMap { rows in
            guard rows.count == 1, let row = rows.first, let root = row.column("root_id")?.int,
                  let room = row.column("room_id")?.int, let id = row.column("device_id")?.int else {
                return connection.eventLoop.makeFailedFuture(MappingError.unknownOrAmbiguousDevice)
            }
            let strings = ["platform", "os_version", "ip", "mac", "subnet", "dns", "gateway"]
            let integers = ["cpu_frequency_mhz", "total_storage_bytes", "used_storage_bytes",
                            "free_storage_bytes", "total_memory_bytes", "used_memory_bytes",
                            "free_memory_bytes", "uptime_seconds", "rssi"]
            let decimals = ["cpu_temperature", "storage_usage_percent", "memory_usage_percent",
                            "battery_level_percent"]
            let fields = strings + integers + decimals
            let insert = """
            INSERT INTO edge_device_metric
                (location_root_id, location_id, device_id, created_at_iso, `timestamp`, reset_reason,
                 \(fields.joined(separator: ", ")))
            SELECT ?, ?, ?, ?, ?, ?, \(fields.map { _ in "?" }.joined(separator: ", ")) FROM DUAL
            WHERE NOT EXISTS (
                SELECT 1 FROM edge_device_metric WHERE device_id = ? AND `timestamp` = ?
            )
            """
            let time = MySQLData(string: createdAt)
            let deviceID = MySQLData(int: id)
            var params = [MySQLData(int: root), MySQLData(int: room), deviceID,
                          MySQLData(string: originalTime), time, MySQLData(int: reset)]
            params += strings.map { json[$0].string.map { MySQLData(string: $0) } ?? .null }
            params += integers.map { text([$0]).flatMap(Int.init).map { MySQLData(int: $0) } ?? .null }
            params += decimals.map { number([$0]) }
            params += [deviceID, time]
            return self.insert(insert, params, on: connection, logger: logger,
                               destination: "edge_device_metric location_id=\(room) device_id=\(id)")
        }
    }
}
