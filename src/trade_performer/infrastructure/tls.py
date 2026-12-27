"""Keep one copy of `truststore` active.

On Windows, databento installs pip-system-certs, which patches Python's TLS layer with the copy of truststore inside pip. httpcore2
(used by huggingface_hub) then loads the separate truststore package, which takes the patched class for the original and calls itself
until Python stops it. Here the patch from pip's copy is replaced by the same patch from the normal package. Certificates are still
checked against the system store.
"""
import importlib
import ssl
import sys


def use_one_truststore() -> None:
    bundled = sys.modules.get("pip._vendor.truststore")
    if bundled is None or not issubclass(ssl.SSLContext, bundled.SSLContext):
        return
    bundled.extract_from_ssl()
    loaded = "truststore" in sys.modules             # If so, it took the other patch for the original class
    import truststore
    if loaded:
        for name in ("_ssl_constants", "_windows", "_api"):
            if f"truststore.{name}" in sys.modules:
                importlib.reload(sys.modules[f"truststore.{name}"])
        # The package removes its own link to _api, so it cannot be reloaded itself. Point its public names at the new code.
        for name in ("SSLContext", "extract_from_ssl", "inject_into_ssl"):
            setattr(truststore, name, getattr(sys.modules["truststore._api"], name))
    truststore.inject_into_ssl()
