import Foundation
import NIO
import NIOHTTP1

/// 现有定时 SELECT 1 更新状态，外部请求不会额外访问数据库。
final class DatabaseHealth {
    private let lock = NSLock()
    private var lastSuccess: TimeInterval?

    func record(_ success: Bool) {
        lock.lock()
        defer { lock.unlock() }
        lastSuccess = success ? ProcessInfo.processInfo.systemUptime : nil
    }

    var ready: Bool {
        lock.lock()
        defer { lock.unlock() }
        guard let lastSuccess else { return false }
        return ProcessInfo.processInfo.systemUptime - lastSuccess < 65
    }
}

final class HealthServer: ChannelInboundHandler {
    typealias InboundIn = HTTPServerRequestPart
    typealias OutboundOut = HTTPServerResponsePart

    private let ready: () -> Bool

    init(ready: @escaping () -> Bool) {
        self.ready = ready
    }

    static func start(group: EventLoopGroup, ready: @escaping () -> Bool) throws -> Channel {
        try ServerBootstrap(group: group)
            .serverChannelOption(ChannelOptions.socketOption(.so_reuseaddr), value: 1)
            .childChannelInitializer { channel in
                channel.pipeline.configureHTTPServerPipeline().flatMap {
                    channel.pipeline.addHandler(HealthServer(ready: ready))
                }
            }
            .bind(host: "0.0.0.0", port: 8044).wait()
    }

    func channelRead(context: ChannelHandlerContext, data: NIOAny) {
        guard case .head(let request) = unwrapInboundIn(data) else { return }
        let status: HTTPResponseStatus
        if request.method == .GET && request.uri == "/health" {
            status = ready() ? .ok : .serviceUnavailable
        } else {
            status = .notFound
        }
        var head = HTTPResponseHead(version: request.version, status: status)
        head.headers.add(name: "Content-Length", value: "0")
        head.headers.add(name: "Connection", value: "close")
        context.write(wrapOutboundOut(.head(head)), promise: nil)
        let channel = context.channel
        context.writeAndFlush(wrapOutboundOut(.end(nil))).whenComplete { _ in
            channel.close(promise: nil)
        }
    }
}
