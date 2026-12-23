//
//  File.swift
//  MQTTServerApp
//
//  Created by hut on 2025/12/5.
//

import Foundation
import MQTTNIO
import MySQLNIO
import NIO
import Logging

class MQTTServerApp {
    private let logger = Logger(label: "com.mqttserver.app")
    private let eventLoopGroup: MultiThreadedEventLoopGroup
    private var mqttClient: MQTTClient?
    private let databaseService: DatabaseService
    
    init() throws {
        // 创建事件循环组
        self.eventLoopGroup = MultiThreadedEventLoopGroup(numberOfThreads: System.coreCount)
        
        // 初始化数据库服务
        self.databaseService = try DatabaseService(eventLoopGroup: eventLoopGroup)
        
        logger.info("应用初始化成功")
        
        Configuration.printConfiguration()
    }
    
    func run() throws {
        // 连接数据库并初始化表
        try databaseService.connect().flatMap { _ in
            return self.databaseService.initializeDatabase()
        }.wait()
        
        databaseService.health.record(true)
        let client = try connectMQTT()
        let health = databaseService.health
        let server = try HealthServer.start(group: eventLoopGroup) {
            client.isActive() && health.ready
        }
        logger.info("订阅就绪，健康检查监听 8044")
        try server.closeFuture.wait()
    }

    private func connectMQTT() throws -> MQTTClient {
        // 创建 MQTT 客户端配置
        let clientConfiguration = MQTTClient.Configuration(
            keepAliveInterval:.seconds(Int64(Configuration.mqttKeepAlive)),
            userName:Configuration.mqttUsername,
            password: Configuration.mqttPassword
        )
        
        // 创建 MQTT 客户端
        self.mqttClient = MQTTClient(
            host: Configuration.mqttHost,
            port: Configuration.mqttPort,
            identifier: Configuration.mqttClientId,
            eventLoopGroupProvider: .shared(eventLoopGroup),
            logger: logger,
            configuration: clientConfiguration
        )
        
        guard let client = mqttClient else {
            throw MQTTError.clientCreationFailed
        }
        
        client.addPublishListener(named: "message-handler") { result in
            self.handleMQTTMessage(result: result)
        }
        // MQTTNIO 不会自动恢复订阅。断线后让 Docker 重新执行完整启动流程。
        client.addCloseListener(named: "restart") { _ in
            self.logger.error("MQTT 连接断开，退出以重新订阅")
            exit(1)
        }
        _ = try client.connect().wait()
        let subscriptions = Configuration.mqttTopics.map {
            MQTTSubscribeInfo(topicFilter: $0, qos: .atLeastOnce)
        }
        let ack = try client.subscribe(to: subscriptions).wait()
        guard ack.returnCodes.count == subscriptions.count, !ack.returnCodes.contains(.failure) else {
            throw MQTTError.subscriptionFailed("Broker 未接受全部订阅")
        }
        logger.info("已订阅主题: \(Configuration.mqttTopics.joined(separator: ", "))")
        return client
    }

    private func handleMQTTMessage(result: Result<MQTTPublishInfo, Error>) {
        switch result {
        case .success(let publishInfo):
            let topic = publishInfo.topicName
            let payload = publishInfo.payload
            
            // 将 ByteBuffer 转换为字符串
            var buffer = payload
            guard let messageString = buffer.readString(length: buffer.readableBytes) else {
                logger.error("无法解析消息内容")
                return
            }
            
            logger.info("收到消息 - 主题: \(topic)")
            
            // 保存到数据库
            databaseService.saveMessage(topic: topic, payload: messageString)
                .whenComplete { result in
                    switch result {
                    case .success:
                        self.logger.info("消息已保存到数据库")
                    case .failure(let error):
                        self.logger.error("保存消息失败: \(error)")
                    }
                }
            
        case .failure(let error):
            logger.error("接收消息时出错: \(error)")
        }
    }
    
}

enum MQTTError: Error {
    case clientCreationFailed
    case connectionFailed(String)
    case subscriptionFailed(String)
}
