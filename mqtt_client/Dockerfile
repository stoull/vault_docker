ARG MQTT_SWIFT_IMAGE=swift:6.2-bookworm
ARG MQTT_RUNTIME_IMAGE=debian:bookworm
FROM ${MQTT_SWIFT_IMAGE} AS builder
WORKDIR /app
COPY Package.swift Package.resolved ./
RUN swift package resolve --only-use-versions-from-resolved-file
COPY Sources/ Sources/
RUN swift build -c release --static-swift-stdlib --disable-automatic-resolution

FROM ${MQTT_RUNTIME_IMAGE}
RUN useradd -u 1100 -m -s /bin/bash mqtt_client \
    && install -d -o mqtt_client -g mqtt_client /app/logs
WORKDIR /app
COPY --from=builder /app/.build/release/MQTTServerApp /app/
RUN touch /app/.http-health
ENV LOG_STDOUT=true
VOLUME ["/app/logs"]
USER mqtt_client
EXPOSE 8044
CMD ["./MQTTServerApp"]
