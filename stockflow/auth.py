import os
import hashlib
import hmac
import base64

def password_hash(password):
    salt=os.urandom(16)
    digest=hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1,dklen=32)
    return "scrypt$"+base64.b64encode(salt).decode()+"$"+base64.b64encode(digest).decode()

def verify_password(password,encoded):
    try:
        version,salt,value=encoded.split("$")
        if version!="scrypt":return False
        digest=hashlib.scrypt(password.encode(),salt=base64.b64decode(salt,validate=True),n=16384,r=8,p=1,dklen=32)
        return hmac.compare_digest(digest,base64.b64decode(value,validate=True))
    except (ValueError,TypeError):
        return False

DUMMY=password_hash("dummy-acct-not-used")
