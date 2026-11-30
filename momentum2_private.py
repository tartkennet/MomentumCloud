"""Owner-only envelope encryption for licensed reports in a public source repository."""
import base64,gzip,json,os
from pathlib import Path
from cryptography.hazmat.primitives import serialization,hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

def seal_report(value,public_key=None):
    public_key=public_key or Path("momentum2-storage-public.pem").read_bytes()
    key=serialization.load_pem_public_key(public_key)
    secret,nonce=os.urandom(32),os.urandom(12)
    raw=gzip.compress(json.dumps(value,separators=(",",":"),allow_nan=False).encode())
    encrypted=AESGCM(secret).encrypt(nonce,raw,b"momentum2-private-v1")
    wrapped=key.encrypt(secret,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    enc=lambda data:base64.b64encode(data).decode()
    return dict(format="M2E1",key=enc(wrapped),nonce=enc(nonce),ciphertext=enc(encrypted))
