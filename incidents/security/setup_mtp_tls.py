"""S3: identidades TLS para o HTTP-MTP com autenticacao mutua (exp2_nativo).

Gera, uma vez:
  ~/.maspy/mtp_ca/            CA local do MTP (ca_key.pem, ca_cert.pem)
  ~/.maspy/mtp_ca/maspy_*     certificado e chave do canal MASPY (servidor do ACC e cliente)
  Jade/tls/jade.jks           keystore do JADE (chave + certificado), pelo keytool do JDK
  Jade/tls/friends.jks        lista de amigos do JADE: so o certificado do canal MASPY
As senhas dos keystores vem de ~/.maspy/secrets (local_secret), nunca do codigo.

Do lado do JADE nao ha codigo: so os parametros oficiais do HTTP-MTP (relatorio documental,
tutorial arquivado e bytecode do jade-4.3.jar), impressos no fim:
  -mtp jade.mtp.http.MessageTransportProtocol(https://127.0.0.1:7778/acc)
  -jade_mtp_http_https_keyStoreFile ... -jade_mtp_http_https_keyStorePass ...
  -jade_mtp_http_https_needClientAuth yes        (o valor e "yes", nao "true")
  -jade_mtp_http_https_trustManagerClass jade.mtp.http.https.FriendListAuthentication
  -jade_mtp_http_https_friendListFile ... -jade_mtp_http_https_friendListFilePass ...
Uso: python security/setup_mtp_tls.py  [--print] [--keep-ca-key]

Revisao DevSecOps (2026-11-12):
  S3: com tudo emitido, a chave privada da CA (ca_key.pem) e apagada; se faltar uma peca, tudo
      e emitido de novo sob uma CA nova. --keep-ca-key a preserva.
  S4: os parametros acima, senhas incluidas, vao para ~/.maspy/secrets/jade_mtp_https.properties,
      lido pela opcao -conf do proprio JADE; a linha de comando do java so leva "-conf <arquivo>".
      O keytool recebe as senhas por variavel de ambiente (-storepass:env).
"""
import datetime
import ipaddress
import json
import os
import subprocess
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "Maspy"))
from xmpp_transport import local_secret  # noqa: E402

CA_DIR = os.path.join(os.path.expanduser("~"), ".maspy", "mtp_ca")
JADE_TLS = os.path.join(ROOT, "Jade", "tls")
KEYTOOL = os.path.join(os.environ.get("JAVA_HOME", r"C:\Program Files\Java\jdk-17"), "bin", "keytool.exe")


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _write(path, data, private=False):
    with open(path, "wb") as f:
        f.write(data)
    if private:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _pem_key(k):
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                           serialization.NoEncryption())


def ensure_ca():
    kp, cp = os.path.join(CA_DIR, "ca_key.pem"), os.path.join(CA_DIR, "ca_cert.pem")
    if os.path.exists(kp) and os.path.exists(cp):
        return (serialization.load_pem_private_key(open(kp, "rb").read(), None),
                x509.load_pem_x509_certificate(open(cp, "rb").read()))
    os.makedirs(CA_DIR, exist_ok=True)
    k = _key()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MASPY local MTP CA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
         .not_valid_after(now + datetime.timedelta(days=3650))
         .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
         .add_extension(x509.KeyUsage(True, False, False, False, False, True, True, False, False), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()), critical=False)
         .sign(k, hashes.SHA256()))
    _write(kp, _pem_key(k), private=True)
    _write(cp, c.public_bytes(serialization.Encoding.PEM))
    return k, c


def issue(name, ca_key, ca_cert):
    """Leaf for server AND client use on this machine (SAN 127.0.0.1 and localhost)."""
    kp, cp = os.path.join(CA_DIR, f"{name}_key.pem"), os.path.join(CA_DIR, f"{name}_cert.pem")
    if os.path.exists(kp) and os.path.exists(cp):
        return serialization.load_pem_private_key(open(kp, "rb").read(), None), \
            x509.load_pem_x509_certificate(open(cp, "rb").read())
    k = _key()
    now = datetime.datetime.now(datetime.timezone.utc)
    c = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
         .issuer_name(ca_cert.subject).public_key(k.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=825))
         .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                                                     x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .add_extension(x509.KeyUsage(True, False, True, False, False, False, False, False, False), critical=True)
         .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(k.public_key()), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
         .sign(ca_key, hashes.SHA256()))
    _write(kp, _pem_key(k), private=True)
    _write(cp, c.public_bytes(serialization.Encoding.PEM))
    return k, c


def keytool(*args, env=None):
    # Passwords go to keytool through the environment (-storepass:env NAME), not on its
    # command line (DevSecOps review S4, 2026-11-12).
    r = subprocess.run([KEYTOOL, *args], capture_output=True, text=True,
                       env={**os.environ, **(env or {})})
    if r.returncode != 0:
        raise RuntimeError(f"keytool {' '.join(args[:2])}: {r.stdout} {r.stderr}")


# JADE's HTTPS parameters, passwords included, in a properties file outside the repository,
# read by JADE's own -conf option: they are no longer on the java command line, where any
# process of the same user (or an administrator) could read them (DevSecOps review S4).
JADE_CONF = os.path.join(os.path.expanduser("~"), ".maspy", "secrets", "jade_mtp_https.properties")


def main():
    jks = os.path.join(JADE_TLS, "jade.jks")
    friends = os.path.join(JADE_TLS, "friends.jks")
    leaves = [os.path.join(CA_DIR, f"{n}_{s}.pem") for n in ("maspy", "jade") for s in ("key", "cert")]
    ca_key_path, ca_cert_path = os.path.join(CA_DIR, "ca_key.pem"), os.path.join(CA_DIR, "ca_cert.pem")
    ks_pass = local_secret("jade_keystore", env="JADE_KEYSTORE_PASS")
    fr_pass = local_secret("jade_friends", env="JADE_FRIENDS_PASS")
    complete = all(os.path.exists(p) for p in leaves + [jks, friends, ca_cert_path])
    if not complete:
        # The CA key is deleted once everything is issued (below), so a missing piece cannot be
        # issued under the old CA: everything is issued again under a new one.
        if not os.path.exists(ca_key_path):
            for p in leaves + [jks, friends, ca_cert_path]:
                if os.path.exists(p):
                    os.remove(p)
        ca_key, ca_cert = ensure_ca()
        issue("maspy", ca_key, ca_cert)
        jade_key, jade_cert = issue("jade", ca_key, ca_cert)
        os.makedirs(JADE_TLS, exist_ok=True)
        env = {"MASPY_KS_PASS": ks_pass, "MASPY_FR_PASS": fr_pass}
        if not os.path.exists(jks):
            p12 = os.path.join(JADE_TLS, "jade.p12")
            _write(p12, pkcs12.serialize_key_and_certificates(
                b"jade", jade_key, jade_cert, [ca_cert],
                serialization.BestAvailableEncryption(ks_pass.encode())), private=True)
            keytool("-importkeystore", "-srckeystore", p12, "-srcstoretype", "PKCS12",
                    "-srcstorepass:env", "MASPY_KS_PASS", "-destkeystore", jks, "-deststoretype", "JKS",
                    "-deststorepass:env", "MASPY_KS_PASS", "-destkeypass:env", "MASPY_KS_PASS",
                    "-noprompt", env=env)
            os.remove(p12)
        if not os.path.exists(friends):
            keytool("-importcert", "-noprompt", "-alias", "maspy", "-file",
                    os.path.join(CA_DIR, "maspy_cert.pem"), "-keystore", friends, "-storetype", "JKS",
                    "-storepass:env", "MASPY_FR_PASS", env=env)
    # DevSecOps review S3 (2026-11-12): with every certificate and keystore issued, the CA's
    # private key is no longer needed, and whoever could read it could issue a certificate
    # "CN=jade" and pass as provider@jade (transport_authenticated). It is deleted.
    if os.path.exists(ca_key_path) and "--keep-ca-key" not in sys.argv:
        os.remove(ca_key_path)
    # Forward slashes: in a .properties file a backslash is an escape character.
    conf = {"jade_mtp_http_https_keyStoreFile": jks.replace(os.sep, "/"),
            "jade_mtp_http_https_keyStorePass": ks_pass,
            "jade_mtp_http_https_needClientAuth": "yes",
            "jade_mtp_http_https_trustManagerClass": "jade.mtp.http.https.FriendListAuthentication",
            "jade_mtp_http_https_friendListFile": friends.replace(os.sep, "/"),
            "jade_mtp_http_https_friendListFilePass": fr_pass}
    os.makedirs(os.path.dirname(JADE_CONF), exist_ok=True)
    _write(JADE_CONF, "".join(f"{k}={v}\n" for k, v in conf.items()).encode("utf-8"), private=True)
    flags = ["-conf", JADE_CONF]
    info = {"ca": ca_cert_path,
            "maspy_cert": os.path.join(CA_DIR, "maspy_cert.pem"),
            "maspy_key": os.path.join(CA_DIR, "maspy_key.pem"),
            "jade_cert": os.path.join(CA_DIR, "jade_cert.pem"),
            "jade_flags": flags}
    if "--print" in sys.argv:
        print(json.dumps(info))           # no password in it: the flags only name the file
    else:
        print("ok:", info)
    return info


if __name__ == "__main__":
    main()
