use hickory_resolver::TokioAsyncResolver;
use snmp::SyncSession;
use cadence::StatsdClient;
use cadence::UdpMetricSink;
use opentelemetry_otlp::WithExportConfig;
use tokio_modbus::client::tcp;
use opcua::client::ClientBuilder;

pub async fn dns_lookup() {
    let resolver = TokioAsyncResolver::tokio_from_system_conf().unwrap();
    let _ = resolver.lookup_ip("lookup.rs.example").await;
}

pub fn snmp_get() {
    let mut sess = SyncSession::new("snmp.rs.example:161", b"fixture-rs-snmp-community", Some(1), 0).unwrap();
    let _ = sess.get(b"1.3.6.1.2.1.1.1.0");
}

pub fn statsd_metric() {
    let sink = UdpMetricSink::from("statsd.rs.example:8125").unwrap();
    let client = StatsdClient::from_sink("app", sink);
    client.incr("orders.created");
}

pub fn otlp_export() {
    let _ = opentelemetry_otlp::new_exporter().tonic().with_endpoint("http://otel.rs.example:4317");
}

pub async fn modbus_read() {
    let _ = tcp::connect("modbus.rs.example:502".parse().unwrap()).await;
}

pub fn opcua_read() {
    let _ = ClientBuilder::new().endpoint("opc.tcp://opcua.rs.example:4840");
}

pub fn syslog_emit() {
    syslog::init_unix(syslog::Facility::LOG_USER, log::LevelFilter::Info).ok();
}
