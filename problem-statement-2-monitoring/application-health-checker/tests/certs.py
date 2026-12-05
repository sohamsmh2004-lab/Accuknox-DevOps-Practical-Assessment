#!/usr/bin/env python3
"""Generate throw-away test certificates with the `openssl` command line tool.

Creates, inside a directory you give it:
  good-ca.crt              a private CA (what you pass to --ca-cert)
  good-server.{crt,key}    server cert signed by good-ca for localhost + 127.0.0.1
  name-server.{crt,key}    server cert signed by good-ca but ONLY for other.example (wrong host)
  rogue-server.{crt,key}   self-signed cert NOT issued by good-ca (untrusted)
  expired-server.{crt,key} server cert signed by good-ca that has already expired

Nothing here is a real secret; the files are created at test time and are
never committed (*.crt / *.key are in .gitignore).
"""
import os
import shutil
import subprocess
import sys


def find_openssl():
    exe = shutil.which("openssl")
    if exe:
        return exe
    for p in (r"C:\Program Files\Git\usr\bin\openssl.exe", r"C:\Program Files\Git\mingw64\bin\openssl.exe"):
        if os.path.exists(p):
            return p
    return None


def _run(openssl, *args, cwd, stdin=None):
    subprocess.run([openssl, *args], cwd=cwd, check=True, capture_output=True, input=stdin)


def _ext(path, san, extra=""):
    with open(path, "w") as f:
        f.write(f"basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                f"extendedKeyUsage=serverAuth\nsubjectAltName={san}\n"
                f"subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n{extra}")


def generate(outdir):
    openssl = find_openssl()
    if not openssl:
        raise RuntimeError("openssl not found")
    os.makedirs(outdir, exist_ok=True)
    kw = {"cwd": outdir}
    # CA
    _run(openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-keyout", "good-ca.key", "-out", "good-ca.crt", "-days", "30", "-subj", "/CN=test-local-ca",
         "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
         "-addext", "subjectKeyIdentifier=hash", **kw)

    def issue(name, san, days=30):
        _ext(os.path.join(outdir, name + ".ext"), san)
        _run(openssl, "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
             "-keyout", name + ".key", "-out", name + ".csr", "-subj", f"/CN={name}", **kw)
        _run(openssl, "x509", "-req", "-in", name + ".csr", "-CA", "good-ca.crt", "-CAkey", "good-ca.key",
             "-CAcreateserial", "-out", name + ".crt", "-days", str(days), "-extfile", name + ".ext", **kw)

    issue("good-server", "DNS:localhost,IP:127.0.0.1")
    issue("name-server", "DNS:other.example")
    # expired: `openssl ca` lets us choose the validity dates (a certificate from 2020)
    _ext(os.path.join(outdir, "expired-server.ext"), "DNS:localhost,IP:127.0.0.1")
    open(os.path.join(outdir, "index.txt"), "w").close()
    with open(os.path.join(outdir, "serial"), "w") as f:
        f.write("1000\n")
    with open(os.path.join(outdir, "ca.cnf"), "w") as f:
        f.write("[ca]\ndefault_ca=CA_default\n[CA_default]\ndatabase=index.txt\nserial=serial\n"
                "new_certs_dir=.\ndefault_md=sha256\npolicy=pol\nunique_subject=no\n"
                "[pol]\ncommonName=supplied\n")
    _run(openssl, "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-keyout", "expired-server.key", "-out", "expired-server.csr", "-subj", "/CN=expired", **kw)
    try:
        _run(openssl, "ca", "-batch", "-config", "ca.cnf", "-cert", "good-ca.crt", "-keyfile", "good-ca.key",
             "-in", "expired-server.csr", "-out", "expired-server.crt", "-extfile", "expired-server.ext",
             "-startdate", "20200101000000Z", "-enddate", "20200102000000Z", "-notext", **kw)
    except subprocess.CalledProcessError:
        for ext in ("crt", "key"):   # could not backdate: the expiry test is skipped
            try:
                os.remove(os.path.join(outdir, "expired-server." + ext))
            except OSError:
                pass
    _run(openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-keyout", "rogue-server.key", "-out", "rogue-server.crt", "-days", "30", "-subj", "/CN=rogue",
         "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1", **kw)
    return outdir


if __name__ == "__main__":
    print(generate(sys.argv[1] if len(sys.argv) > 1 else "certs-out"))
