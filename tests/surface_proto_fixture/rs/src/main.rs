use ldap3::LdapConn;
use lettre::SmtpTransport;
use reqwest::Client;
use snmp::SyncSession;
use std::net::TcpListener;
use tokio_modbus::client::tcp;

fn serve_feed() -> std::io::Result<()> {
    let listener = TcpListener::bind("0.0.0.0:7500")?;
    for stream in listener.incoming() {
        let _ = stream?;
    }
    Ok(())
}

pub fn ldap_bind() -> ldap3::Result<()> {
    let mut ldap = LdapConn::new("ldap://dir.shop-rs.example:389")?;
    ldap.simple_bind("cn=admin,dc=example", "SURFEXT-RS-LDAP-PW")?.success()?;
    Ok(())
}

pub fn send_dangerous() {
    let mailer = SmtpTransport::builder_dangerous("smtp.shop-rs.example").build();
    let _ = mailer;
}

pub fn snmp_get() {
    let mut sess = SyncSession::new("snmp.shop-rs.example:161", b"SURFEXT-RS-SNMP-COMM", Some(1), 0).unwrap();
    let _ = sess.get(b"1.3.6.1.2.1.1.1.0");
}

pub fn lenient_http() -> Client {
    Client::builder().danger_accept_invalid_certs(true).build().unwrap()
}

pub async fn fetch_url(url: String) {
    let _ = reqwest::get(url).await;
}

pub async fn modbus_read() {
    let _ = tcp::connect("modbus.shop-rs.example:502".parse().unwrap()).await;
}

fn main() {
    let _ = serve_feed();
}
