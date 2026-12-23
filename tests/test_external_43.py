"""Issue #43: SSH / SFTP / SCP, FTP / FTPS / TFTP, SMB, Telnet, inventory-only RDP / VNC."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.external import external  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.query import impact  # noqa: E402

FX = ROOT / "tests" / "external_fixture" / "remote43"
SSH = "external:ssh:backup.example.net:22"
SSH_BAD = "external:ssh:legacy.example.net:22"
SFTP = "external:sftp:files.example.net:22"
FTP = "external:ftp:ftp.example.net:21"
FTPS = "external:ftps:ftps.example.net:990"
SMB = "external:smb:nas.example.net:445"
SCP_HOST = "external:scp:drop.example.net:22"
RDP = "external:rdp:rdp.example.net:3389"
VNC = "external:vnc:vnc.example.net:5900"
SECRETS = (b"fixture-ssh-literal-pw", b"fixture-ts-literal-pw")


def cli(*a):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *a], cwd=ROOT, capture_output=True, text=True)


@pytest.fixture(scope="module")
def remote_db(tmp_path_factory):
    db = tmp_path_factory.mktemp("remote43") / "g.db"
    index_project(FX, db, "remote43")
    return db


def _ext(st):
    return {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='external'")}


def _ct(st):
    return [(r["src"], r["dst"], json.loads(r["attrs"] or "{}")) for r in st.q(
        "SELECT src, dst, attrs FROM edges WHERE kind='CONNECTS_TO'")]


def test_ssh_exec_sftp_ftp_ftps_smb(remote_db):
    st = GraphStore(remote_db)
    e, ct = _ext(st), _ct(st)
    assert SSH in e and SFTP in e and FTP in e and FTPS in e and SMB in e
    assert e[SSH]["protocol"] == "ssh" and e[SSH].get("auth") in ("key", "password", "unknown")
    assert e[SFTP]["protocol"] == "sftp"
    assert e[FTP]["tls"] is False and e[FTP].get("plaintext") is True
    assert e[FTPS]["protocol"] == "ftps" and e[FTPS].get("tls") is True
    assert any(d == SSH and a.get("op") == "exec" for _s, d, a in ct)
    assert any(d == SFTP and a.get("op") == "upload" for _s, d, a in ct)
    assert any(d == FTP and a.get("op") in ("upload", "connect") for _s, d, a in ct)
    assert any(d == FTPS for _s, d, _a in ct)
    assert any(d == SMB for _s, d, _a in ct)
    assert any(s.endswith("list_smb") and d == SMB for s, d, _a in ct)
    callers = {c["name"] for c in impact(st, SFTP)["callers"]}
    assert any("upload_sftp" in n or "sftpUpload" in n or "sftp_put" in n for n in callers) or any(
        "sftp" in (s or "").lower() for s, d, _a in ct if d == SFTP)


def test_host_key_off_and_literal_password(remote_db):
    st = GraphStore(remote_db)
    e = _ext(st)
    assert SSH_BAD in e
    assert e[SSH_BAD].get("host_key_check") == "off"
    assert e[SSH_BAD].get("credential_literal") is True or e[SSH_BAD].get("credential_source") == "literal"
    raw = remote_db.read_bytes()
    for secret in SECRETS:
        assert secret not in raw
    listed = external(st, protocol="ssh")
    assert any(s["id"] == SSH_BAD for s in listed["systems"])


def test_key_from_repo(remote_db):
    e = _ext(GraphStore(remote_db))
    assert e[SSH].get("key_from_repo") is True or e[SSH].get("auth") == "key"


def test_command_line_scp_rsync(remote_db):
    st = GraphStore(remote_db)
    e, ct = _ext(st), _ct(st)
    assert SCP_HOST in e
    assert any(d == SCP_HOST and a.get("op") == "upload" for _s, d, a in ct)
    assert any("drop.example.net" in d for _s, d, _a in ct)
    r = cli("external", "--db", str(remote_db), "--protocol", "scp")
    assert r.returncode == 0 and "drop.example.net" in r.stdout
    rsync = cli("external", "--db", str(remote_db), "--protocol", "ssh")
    assert rsync.returncode == 0 and "drop.example.net" in rsync.stdout


def test_unc_and_mount_heuristic(remote_db):
    st = GraphStore(remote_db)
    e, ct = _ext(st), _ct(st)
    assert SMB in e
    assert e[SMB].get("heuristic") is True or any(
        d == SMB and (a.get("heuristic") or a.get("via") in ("unc", "mount", "fstab")) for _s, d, a in ct)
    vias = {a.get("via") for _s, d, a in ct if d == SMB}
    assert vias & {"unc", "mount", "fstab"}
    assert "smbprotocol" in vias or "smbclient" in vias


def test_rdp_vnc_inventory_only(remote_db):
    st = GraphStore(remote_db)
    e, ct = _ext(st), _ct(st)
    vnc_ids = [i for i in e if i.startswith("external:vnc:")]
    rdp_ids = [i for i in e if i.startswith("external:rdp:")]
    assert rdp_ids, "xfreerdp launcher records an RDP inventory node"
    assert vnc_ids, "noVNC RFB / vncviewer records a VNC inventory node"
    assert all(e[i].get("inventory_only") is True for i in rdp_ids + vnc_ids)
    r = cli("external", "--db", str(remote_db), "--protocol", "rdp")
    assert r.returncode == 0 and "rdp.example.net" in r.stdout
    r = cli("external", "--db", str(remote_db), "--protocol", "vnc")
    assert r.returncode == 0 and "vnc.example.net" in r.stdout
    from cg_code_graph import mcp_server
    prev = mcp_server._st
    mcp_server._st = lambda: st
    try:
        out = str(mcp_server.external_systems(protocol="sftp"))
    finally:
        mcp_server._st = prev
    assert "files.example.net" in out
    callers = {c["name"] for c in impact(st, rdp_ids[0])["callers"]}
    assert callers or any(d == rdp_ids[0] for _s, d, _a in ct)


@pytest.mark.skipif(not (ROOT / "cg_code_graph" / "plugins" / "ts" / "extractor" / "node_modules").exists(),
                    reason="run npm ci in cg_code_graph/plugins/ts/extractor")
def test_ts_ssh_sftp_ftp_novnc(remote_db):
    e = _ext(GraphStore(remote_db))
    assert "external:ssh:jump.example.net:22" in e or "external:ssh:loose.example.net:22" in e
    loose = e.get("external:ssh:loose.example.net:22")
    if loose:
        assert loose.get("host_key_check") == "off"
    assert any(i.startswith("external:vnc:") and "vnc.example.net" in i for i in e)


def test_rust_ssh_command(remote_db):
    e = _ext(GraphStore(remote_db))
    assert SSH in e
    st = GraphStore(remote_db)
    assert any("ssh_cli" in s or s.endswith("lib.rs") or "script:rs/" in s
               for s, d, _a in _ct(st) if d == SSH)


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_php_ssh_sftp_ftp(remote_db):
    e = _ext(GraphStore(remote_db))
    assert SSH in e and SFTP in e and FTP in e and FTPS in e
