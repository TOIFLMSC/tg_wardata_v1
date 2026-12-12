"""Local DPAPI vault, scoped to the Windows account running WarData."""

import ctypes as ct
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


class Blob(ct.Structure):
    _fields_ = [("size", ct.c_uint32), ("data", ct.c_void_p)]


def _transform(value: bytes, *, encrypt: bool) -> bytes:
    if os.name != "nt":
        raise OSError("Нужен профиль Windows")
    buffer = ct.create_string_buffer(value)
    source = Blob(len(value), ct.addressof(buffer))
    output = Blob()
    crypt = ct.windll.crypt32
    function = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    try:
        if not function(ct.byref(source), None, None, None, None, 1, ct.byref(output)):
            raise OSError("Проверьте профиль Windows")
        return ct.string_at(output.data, output.size)
    finally:
        ct.memset(ct.addressof(buffer), 0, len(buffer))
        if output.data:
            ct.memset(output.data, 0, output.size)
            ct.windll.kernel32.LocalFree(ct.c_void_p(output.data))


def unseal(path: Path) -> str:
    return _transform(bytes.fromhex(path.read_text("ascii")), encrypt=False).decode("utf-16-le")


def seal(path: Path, text: str):
    ciphertext = _transform(text.encode("utf-16-le"), encrypt=True).hex()
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(ciphertext.encode("ascii"))
    temp = Path(out.name)
    try:
        if unseal(temp) != text:
            raise OSError("Ошибка проверки шифрования")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
