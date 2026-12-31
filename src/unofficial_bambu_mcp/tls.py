"""TLS with the printer, checked before the LAN access code is sent.

Every Bambu Lab printer has a certificate signed by Bambu Lab whose common name is the printer's serial number.
Bambu Studio ships the root certificates in resources/cert/printer.cer: they are read from the installed program.
UBMCP_TLS_VERIFY=false turns the check off, for a printer whose certificate cannot be checked."""
import os
import ssl

from . import studio


class TlsError(RuntimeError):
    pass


def verify_enabled():
    return os.environ.get("UBMCP_TLS_VERIFY", "true").strip().lower() not in ("0", "false", "no", "off")


def ca_file():
    env = os.environ.get("UBMCP_PRINTER_CA")
    if env:
        return env
    res = studio.resources_dir()
    path = os.path.join(res, "cert", "printer.cer") if res else None
    return path if path and os.path.isfile(path) else None


def context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False                       # the name is the serial number, in the CN only: checked in check()
    if not verify_enabled():
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    ca = ca_file()
    if not ca:
        raise TlsError("Bambu Studio's printer certificates (resources/cert/printer.cer) were not found, so the printer "
                       "cannot be recognized: install Bambu Studio or set UBMCP_PRINTER_CA")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=ca)
    if hasattr(ssl, "VERIFY_X509_STRICT"):
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT  # Bambu's certificates lack extensions Python 3.13 asks for
    return ctx


def common_name(cert):
    for rdn in (cert or {}).get("subject", ()):
        for key, value in rdn:
            if key == "commonName":
                return value
    return None


def check(sock, serial):
    """The connected device must be the printer with this serial number. Closes the socket and raises otherwise."""
    if not verify_enabled():
        return sock
    if common_name(sock.getpeercert()) != serial:
        sock.close()
        raise TlsError("the device at this address is not the printer that was asked for (its certificate has another "
                       "serial number): nothing was sent to it")
    return sock


def wrap(raw, serial, ctx=None, session=None):
    """A checked TLS connection over a connected socket."""
    try:
        sock = (ctx or context()).wrap_socket(raw, server_hostname=serial, session=session)
    except ssl.SSLCertVerificationError as e:
        raw.close()
        raise TlsError(f"the printer's certificate was not accepted ({e.verify_message}): nothing was sent to it") from e
    except BaseException:
        raw.close()
        raise
    return check(sock, serial)
