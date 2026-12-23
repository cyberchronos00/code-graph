use lettre::SmtpTransport;

pub fn send_implicit() {
    let mailer = SmtpTransport::relay("smtp.lettre.example").unwrap().build();
    let _ = mailer;
}

pub fn send_starttls() {
    let mailer = SmtpTransport::starttls_relay("smtp.starttls.lettre.example").unwrap().build();
    let _ = mailer;
}

pub fn send_dangerous() {
    let mailer = SmtpTransport::builder_dangerous("smtp.danger.lettre.example").build();
    let _ = mailer;
}

pub async fn fetch_imap() {
    let _ = async_imap::connect(("imap.lettre.example", 993)).await;
}
