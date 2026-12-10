"""One-off repair: inject EasyTimeSync ``phopylslhelper`` into XDF StreamHeaders.

For App-LabRecorder / Flutter XDFs that have channel labels and samples but lack
``desc/phopylslhelper`` (``stream_start_datetime`` + ``stream_start_lsl_local_offset_seconds``),
so PhoOffline ``LabRecorderXDF`` full load fails.

Reconstruction (per stream):
  - ``stream_start_datetime`` <- XDF FileHeader ``info.datetime`` (UTC readable str)
  - ``stream_start_lsl_local_offset_seconds`` <- ``min(time_stamps)`` for that stream

Writes ``*_synced.xdf`` next to each input by default (does not modify library code).

Usage:
    uv run python run_repair_xdf_stream_sync_metadata.py path/to/a.xdf path/to/b.xdf
    uv run python run_repair_xdf_stream_sync_metadata.py --inplace --verify path/to/a.xdf
"""

from __future__ import annotations

import argparse
import io
import struct
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pyxdf
from phopylslhelper.general_helpers import readable_dt_str

XDF_MAGIC = b"XDF:"
TAG_FILE_HEADER = 1
TAG_STREAM_HEADER = 2
PHOPYLSLHELPER_VERSION = "1.0.3"


def _read_varlen_int(f: io.BufferedReader) -> int:
	nbytes = f.read(1)
	if not nbytes:
		raise EOFError
	n = nbytes[0]
	if n == 1:
		raw = f.read(1)
		if len(raw) != 1:
			raise EOFError
		return raw[0]
	if n == 4:
		raw = f.read(4)
		if len(raw) != 4:
			raise EOFError
		return struct.unpack("<I", raw)[0]
	if n == 8:
		raw = f.read(8)
		if len(raw) != 8:
			raise EOFError
		return struct.unpack("<Q", raw)[0]
	raise ValueError(f"Unsupported XDF VarLenInt nbytes={n}")


def _encode_varlen_int(value: int) -> bytes:
	if value < 0:
		raise ValueError(value)
	if value < 256:
		return bytes([1, value])
	if value <= 0xFFFFFFFF:
		return b"\x04" + struct.pack("<I", value)
	return b"\x08" + struct.pack("<Q", value)


def _parse_file_header_datetime(header: dict) -> datetime:
	raw = header["info"]["datetime"][0]
	# LabRecorder / Flutter: 2026-12-09T19:08:12-0800
	for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
		try:
			return datetime.strptime(raw, fmt).astimezone(timezone.utc)
		except ValueError:
			continue
	dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
	if dt.tzinfo is None:
		dt = dt.replace(tzinfo=timezone.utc)
	return dt.astimezone(timezone.utc)


def _unwrap(v):
	if isinstance(v, list) and len(v) == 1:
		return v[0]
	return v


def collect_sync_plan(path: Path) -> Tuple[datetime, Dict[int, float], Dict[int, str]]:
	"""Return (file_datetime_utc, stream_id -> min_timestamp, stream_id -> name)."""
	streams, header = pyxdf.load_xdf(str(path))
	file_dt = _parse_file_header_datetime(header)
	offsets: Dict[int, float] = {}
	names: Dict[int, str] = {}
	for stream in streams:
		info = stream["info"]
		sid = int(_unwrap(info["stream_id"]))
		name = str(_unwrap(info.get("name")) or f"stream_{sid}")
		ts = np.asarray(stream.get("time_stamps"), dtype=np.float64)
		if ts.size == 0:
			raise ValueError(f"{path.name}: stream {sid} ({name}) has no time_stamps")
		offsets[sid] = float(np.nanmin(ts))
		names[sid] = name
	return file_dt, offsets, names


def _inject_phopylslhelper(xml_bytes: bytes, stream_start_datetime: str, offset_seconds: float) -> bytes:
	text = xml_bytes.decode("utf-8")
	# Preserve XML declaration if present
	decl = ""
	body = text
	if body.lstrip().startswith("<?xml"):
		end = body.find("?>")
		if end >= 0:
			decl = body[: end + 2]
			body = body[end + 2 :]

	root = ET.fromstring(body)
	# Root may be <info> or document with <info>
	info_el = root if root.tag == "info" else root.find("info")
	if info_el is None:
		raise ValueError("StreamHeader XML missing <info>")

	desc = info_el.find("desc")
	if desc is None:
		desc = ET.SubElement(info_el, "desc")

	existing = desc.find("phopylslhelper")
	if existing is not None:
		desc.remove(existing)

	pho = ET.SubElement(desc, "phopylslhelper")
	ET.SubElement(pho, "version").text = PHOPYLSLHELPER_VERSION
	ET.SubElement(pho, "stream_start_datetime").text = stream_start_datetime
	ET.SubElement(pho, "stream_start_lsl_local_offset_seconds").text = f"{offset_seconds:.16g}"

	patched_body = ET.tostring(root, encoding="unicode")
	# ElementTree may omit XML declaration; restore original if we had one
	if decl:
		return (decl + "\n" + patched_body).encode("utf-8")
	return patched_body.encode("utf-8")


def _write_chunk(out: io.BufferedWriter, tag: int, content: bytes, stream_id: Optional[int] = None) -> None:
	payload = bytearray()
	payload += struct.pack("<H", tag)
	if stream_id is not None:
		payload += struct.pack("<I", stream_id)
	payload += content
	out.write(_encode_varlen_int(len(payload)))
	out.write(payload)


def repair_xdf_file(src: Path, dst: Path, *, force: bool = False) -> Dict[int, float]:
	"""Rewrite *src* to *dst* with phopylslhelper injected into each StreamHeader. Returns offsets used."""
	file_dt, offsets, names = collect_sync_plan(src)
	readable = readable_dt_str(file_dt)  # UTC readable for EasyTimeSync parser

	with open(src, "rb") as fin, open(dst, "wb") as fout:
		magic = fin.read(4)
		if magic != XDF_MAGIC:
			raise ValueError(f"{src}: missing XDF: magic (got {magic!r})")
		fout.write(magic)

		patched = 0
		while True:
			try:
				chunklen = _read_varlen_int(fin)
			except EOFError:
				break
			except ValueError:
				# truncated / corrupt tail — stop
				break

			tag_raw = fin.read(2)
			if len(tag_raw) != 2:
				break
			tag = struct.unpack("<H", tag_raw)[0]
			stream_id: Optional[int] = None
			content_len = chunklen - 2
			if tag in (2, 3, 4, 6):
				sid_raw = fin.read(4)
				if len(sid_raw) != 4:
					break
				stream_id = struct.unpack("<I", sid_raw)[0]
				content_len = chunklen - 6
			content = fin.read(content_len)
			if len(content) != content_len:
				break

			if tag == TAG_STREAM_HEADER:
				assert stream_id is not None
				if stream_id not in offsets:
					raise ValueError(f"{src.name}: StreamHeader id={stream_id} not found in pyxdf plan")
				# Skip inject if already present unless --force
				if (b"<phopylslhelper>" in content) and not force:
					_write_chunk(fout, tag, content, stream_id=stream_id)
					continue
				new_xml = _inject_phopylslhelper(content, readable, offsets[stream_id])
				_write_chunk(fout, tag, new_xml, stream_id=stream_id)
				patched += 1
				print(f"  patched stream_id={stream_id} name={names.get(stream_id)!r} offset={offsets[stream_id]:.6f}")
			else:
				_write_chunk(fout, tag, content, stream_id=stream_id)

		if patched == 0 and not force:
			print(f"  no StreamHeaders patched (already had phopylslhelper?)")

	print(f"  wrote {dst} (file_datetime={readable})")
	return offsets


def verify_load(path: Path) -> None:
	from phopymnehelper.xdf_files import LabRecorderXDF

	obj = LabRecorderXDF.init_from_lab_recorder_xdf_file(path)
	print(f"  verify OK: file_datetime={obj.file_datetime}, n_streams={len(obj.stream_infos)}")
	cols = [c for c in ("name", "stream_start_datetime", "stream_start_lsl_local_offset_seconds") if c in obj.stream_infos.columns]
	print(obj.stream_infos[cols].to_string(index=False))


def main(argv: Optional[List[str]] = None) -> int:
	parser = argparse.ArgumentParser(description="Inject EasyTimeSync phopylslhelper into XDF StreamHeaders")
	parser.add_argument("xdfs", nargs="+", type=Path, help="Input .xdf path(s)")
	parser.add_argument("--inplace", action="store_true", help="Overwrite input files (writes .tmp then replaces)")
	parser.add_argument("--suffix", default="_synced", help="Suffix before .xdf when not --inplace (default: _synced)")
	parser.add_argument("--force", action="store_true", help="Replace existing phopylslhelper blocks")
	parser.add_argument("--verify", action="store_true", help="Load repaired file with LabRecorderXDF")
	args = parser.parse_args(argv)

	rc = 0
	for src in args.xdfs:
		src = Path(src).expanduser().resolve()
		if not src.is_file():
			print(f"SKIP missing: {src}")
			rc = 1
			continue
		if src.stat().st_size == 0:
			print(f"SKIP empty: {src}")
			rc = 1
			continue
		print(f"\n=== {src.name} ===")
		if args.inplace:
			tmp = src.with_suffix(src.suffix + ".tmp")
			dst = tmp
		else:
			dst = src.with_name(f"{src.stem}{args.suffix}{src.suffix}")
		try:
			repair_xdf_file(src, dst, force=args.force)
			if args.inplace:
				tmp.replace(src)
				out_path = src
			else:
				out_path = dst
			if args.verify:
				verify_load(out_path)
		except Exception as e:
			print(f"FAILED: {type(e).__name__}: {e}")
			rc = 1
			if args.inplace and dst.exists():
				dst.unlink(missing_ok=True)
	return rc


if __name__ == "__main__":
	raise SystemExit(main())
