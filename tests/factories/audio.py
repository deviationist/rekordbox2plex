"""Small synthetic audio files: a complete AIFF and a tag-only MP3."""

import io
import struct

from mutagen.id3 import ID3, TDRC, TIT2, TPE1

SAMPLE_RATE_44100 = bytes([0x40, 0x0E, 0xAC, 0x44, 0, 0, 0, 0, 0, 0])


def chunk(cid: bytes, data: bytes) -> bytes:
    pad = b"\x00" if len(data) & 1 else b""
    return cid + struct.pack(">I", len(data)) + data + pad


def aiff_bytes(name=None, frames=1000, id3_title=None, aifc=False) -> bytes:
    """16-bit stereo AIFF, or AIFF-C with ``aifc``. ``name`` is the native NAME
    chunk's text, ``id3_title`` the title in the ID3 chunk."""
    samples = bytes(i % 251 for i in range(frames * 4))
    comm = struct.pack(">hIh", 2, frames, 16) + SAMPLE_RATE_44100
    body = b""
    if aifc:
        body += chunk(b"FVER", struct.pack(">I", 0xA2805140))
        comm += b"NONE\x0enot compressed\x00"
    body += chunk(b"COMM", comm)
    if name is not None:
        body += chunk(b"NAME", name.encode())
    body += chunk(b"SSND", bytes(8) + samples)
    if id3_title is not None:
        tag = io.BytesIO()
        id3_with_title(id3_title).save(tag)
        body += chunk(b"ID3 ", tag.getvalue())
    form = b"AIFC" if aifc else b"AIFF"
    return b"FORM" + struct.pack(">I", len(body) + 4) + form + body


def id3_with_title(title) -> ID3:
    tags = ID3()
    tags.add(TIT2(encoding=3, text=[title]))
    return tags


def chunks(data: bytes) -> list:
    """[(chunk id, data)] of an AIFF, in file order."""
    found, at = [], 12
    while at < len(data):
        size = struct.unpack(">I", data[at + 4 : at + 8])[0]
        found.append((data[at : at + 4], data[at + 8 : at + 8 + size]))
        at += 8 + size + (size & 1)
    return found


def write_aiff(path, name=None, frames=1000, **options):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(aiff_bytes(name, frames, **options))
    return path


def write_mp3(path, title="Title", artist="Artist", year=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    if title is not None:
        tags.add(TIT2(encoding=3, text=[title]))
    tags.add(TPE1(encoding=3, text=[artist]))
    if year:
        tags.add(TDRC(encoding=3, text=[year]))
    tags.save(str(path))
    return path
