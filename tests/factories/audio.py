"""Small synthetic audio files: a complete AIFF and a tag-only MP3."""

import struct

from mutagen.id3 import ID3, TDRC, TIT2, TPE1

SAMPLE_RATE_44100 = bytes([0x40, 0x0E, 0xAC, 0x44, 0, 0, 0, 0, 0, 0])


def chunk(cid: bytes, data: bytes) -> bytes:
    pad = b"\x00" if len(data) & 1 else b""
    return cid + struct.pack(">I", len(data)) + data + pad


def aiff_bytes(name=None, frames=1000) -> bytes:
    """16-bit stereo AIFF. ``name`` is the native NAME chunk's text."""
    samples = bytes(i % 251 for i in range(frames * 4))
    body = chunk(b"COMM", struct.pack(">hIh", 2, frames, 16) + SAMPLE_RATE_44100)
    if name is not None:
        body += chunk(b"NAME", name.encode())
    body += chunk(b"SSND", bytes(8) + samples)
    return b"FORM" + struct.pack(">I", len(body) + 4) + b"AIFF" + body


def write_aiff(path, name=None, frames=1000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(aiff_bytes(name, frames))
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
