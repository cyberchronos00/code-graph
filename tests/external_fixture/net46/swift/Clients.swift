import OpenTelemetry
import SwiftOtel

func otlpExport() {
    let exporter = OtlpTraceExporter(endpoint: "http://otel.swift.example:4317")
    _ = exporter
}
