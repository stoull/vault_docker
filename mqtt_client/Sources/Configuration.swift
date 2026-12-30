//
//  File.swift
//  MQTTServerApp
//
//  Created by hut on 2025/12/5.
//

import Foundation

enum Configuration {
    // MQTT 配置
    static let mqttHost = ProcessInfo.processInfo.environment["MQTT_HOST"] ??  "mosquitto"
    static let mqttPort = Int(ProcessInfo.processInfo.environment["MQTT_PORT"] ?? "1883") ?? 1883
    static let mqttUsername = ProcessInfo.processInfo.environment["MQTT_USERNAME"] ?? "admin"
    static let mqttPassword = ProcessInfo.processInfo.environment["MQTT_PASSWORD"] ?? ""
    static let mqttClientId = ProcessInfo.processInfo.environment["MQTT_CLIENT_ID"] ?? "swift-mqtt-client-\(UUID().uuidString)"
    static let mqttTopic = ProcessInfo.processInfo.environment["MQTT_TOPIC"] ?? "test/data"
    // 支持多个主题，用逗号分隔，例如: "test/data,sensor/temperature,device/status"
    static let mqttTopics: [String] = {
        let env = ProcessInfo.processInfo.environment
        let topics = env["MQTT_TOPICS"] ?? mqttTopic
        // 独立运行时也兼容仅指定旧主题的配置。Compose 可能已合并两组订阅。
        let environmentTopics = env["MQTT_ENV_TOPICS"] ?? "home/+/env/+/state,home/+/env/+/metrics"
        var seen = Set<String>()
        return (topics + "," + environmentTopics).split(separator: ",")
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty && seen.insert($0).inserted }
    }()
    static let mqttUseSSL = ProcessInfo.processInfo.environment["MQTT_USE_SSL"] == "true"
    static let mqttKeepAlive = Int(ProcessInfo.processInfo.environment["MQTT_KEEP_ALIVE"] ?? "60") ?? 60
    
    // MariaDB 配置
    static let dbHost = ProcessInfo.processInfo.environment["DB_HOST"] ?? "mariadb"
    static let dbPort = Int(ProcessInfo.processInfo.environment["DB_PORT"] ?? "3306") ?? 3306
    static let dbUsername = ProcessInfo.processInfo.environment["DB_USERNAME"] ?? "hut"
    static let dbPassword = ProcessInfo.processInfo.environment["DB_PASSWORD"] ?? ""
    static let dbDatabase = ProcessInfo.processInfo.environment["DB_DATABASE"] ?? "home_db"
    
    // 打印配置（用于调试，注意不要打印敏感信息）
    static func printConfiguration() {
        logger.info("=== 配置信息 ===")
        logger.info("MQTT Broker: \(mqttHost):\(mqttPort)")
        logger.info("MQTT Username: \(mqttUsername.isEmpty ? "(未设置)" : "***")")
        logger.info("MQTT Password: \(mqttPassword.isEmpty ? "(未设置)" : "***")")
        logger.info("MQTT Use SSL: \(mqttUseSSL)")
        logger.info("MQTT Topics: \(mqttTopics.joined(separator: ", "))")
        logger.info("MQTT Client ID: \(mqttClientId)")
        logger.info("Database: \(dbUsername)@\(dbHost):\(dbPort)/\(dbDatabase)")
        logger.info("================")
    }
}
