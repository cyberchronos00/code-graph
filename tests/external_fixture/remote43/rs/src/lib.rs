use std::process::Command;

pub fn ssh_cli() {
    let _ = Command::new("ssh")
        .arg("deploy@backup.example.net")
        .arg("uptime")
        .status();
}
