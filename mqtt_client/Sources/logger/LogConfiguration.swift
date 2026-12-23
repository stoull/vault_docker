//
//  LogConfiguration.swift
//  MQTTServerApp
//
//  Created by Hut on 2025/12/9.
//
import Logging
import Foundation

final class SafeLogConfiguration {
    private static let configureOnce: Void = {
        let directory = URL(fileURLWithPath: "./logs", isDirectory: true)
        let primary = directory.appendingPathComponent("server.log", isDirectory: false)
        var isDirectory: ObjCBool = false
        let legacyDirectory = FileManager.default.fileExists(
            atPath: primary.path, isDirectory: &isDirectory
        ) && isDirectory.boolValue
        // 旧版镜像可能在持久卷中留下同名目录，保留目录及其内容。
        let logFileURL = legacyDirectory
            ? directory.appendingPathComponent("server-fallback.log", isDirectory: false)
            : primary
        if legacyDirectory {
            print("server.log 是目录，日志将写入 \(logFileURL.path)")
        }

        LoggingSystem.bootstrap { label in
            do {
                let fileHandler = try AdvancedFileLogHandler(
                    label: label,
                    fileURL: logFileURL,
                    maxFileSize: 50 * 1024 * 1024,
                    maxBackupCount: 10
                )
                if isTestMode || ProcessInfo.processInfo.environment["LOG_STDOUT"] == "true" {
                    return MultiplexLogHandler([fileHandler, StreamLogHandler.standardOutput(label: label)])
                }
                return fileHandler
            } catch {
                print("无法打开日志文件 \(logFileURL.path)，改用标准输出：\(error)")
                return StreamLogHandler.standardOutput(label: label)
            }
        }
    }()

    static func configure() {
        _ = configureOnce
    }
}
