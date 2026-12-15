"""Minimal HL7 v2 reader for ORU^R01 vitals messages.

Segments are separated by carriage returns (newlines are accepted too) and
messages start at MSH. Only the fields the pipeline uses are exposed; a
message that lacks them raises :class:`MessageError` so it can be
quarantined while the rest of the file continues.
"""
from __future__ import annotations

from dataclasses import dataclass, field


class MessageError(ValueError):
    pass


@dataclass
class Obx:
    index: int
    value_type: str
    code: str
    value: str
    unit: str
    status: str
    time: str
    device: str
    raw: str


@dataclass
class Message:
    control_id: str
    sending_app: str
    sent_at: str
    mrn: str
    encounter: str
    bed: str
    obx: list[Obx] = field(default_factory=list)
    raw: str = ""


def split_messages(text: str) -> list[str]:
    segments = [s for s in text.replace("\r\n", "\r").replace("\n", "\r").split("\r") if s.strip()]
    messages: list[list[str]] = []
    for seg in segments:
        if seg.startswith("MSH|"):
            messages.append([seg])
        elif messages:
            messages[-1].append(seg)
        else:
            raise MessageError("segments before the first MSH")
    return ["\r".join(m) for m in messages]


def _f(fields: list[str], i: int) -> str:
    return fields[i] if i < len(fields) else ""


def _c(value: str, i: int = 0) -> str:
    parts = value.split("^")
    return parts[i] if i < len(parts) else ""


def parse(raw: str) -> Message:
    segs = {}
    obx: list[Obx] = []
    for n, seg in enumerate(raw.split("\r")):
        fields = seg.split("|")
        kind = fields[0]
        if kind == "OBX":
            # OBX-1 set id, 2 type, 3 id, 5 value, 6 units, 11 status, 14 time, 18 equipment instance
            obx.append(Obx(n, _f(fields, 2), _c(_f(fields, 3)), _f(fields, 5), _c(_f(fields, 6)), _f(fields, 11), _f(fields, 14),
                           _c(_f(fields, 18)), seg))
        else:
            segs.setdefault(kind, fields)
    msh = segs.get("MSH")
    if not msh or _f(msh, 1) != "^~\\&":
        raise MessageError("missing or malformed MSH")
    # MSH field numbering is shifted by one because MSH-1 is the separator itself.
    msg_type = _f(msh, 8)
    if not msg_type.startswith("ORU^R01"):
        raise MessageError(f"unsupported message type {msg_type!r}")
    pv1, pid = segs.get("PV1"), segs.get("PID")
    if pid is None or not _c(_f(pid, 3)):
        raise MessageError("missing PID-3 patient identifier")
    if pv1 is None or not _c(_f(pv1, 19)):
        raise MessageError("missing PV1-19 visit number")
    if not _f(msh, 9) or not _f(msh, 6):
        raise MessageError("missing MSH-10 control id or MSH-7 time")
    return Message(
        control_id=_f(msh, 9), sending_app=_c(_f(msh, 2)), sent_at=_f(msh, 6), mrn=_c(_f(pid, 3)), encounter=_c(_f(pv1, 19)),
        bed=_f(pv1, 3), obx=obx, raw=raw,
    )


def build(control_id: str, gateway: str, sent_at: str, mrn: str, encounter: str, bed: str, obx: list[tuple]) -> str:
    """Write one ORU^R01. ``obx`` items are (code, mdc name, value, unit, time, device, value type)."""
    segs = [
        f"MSH|^~\\&|{gateway}|HOSP|ETIO|HOSP|{sent_at}||ORU^R01|{control_id}|P|2.6",
        f"PID|1||{mrn}^^^HOSP^MR",
        "PV1|1|I|" + bed + "|" * 15 + f"|{encounter}",  # visit number is PV1-19
        f"OBR|1|||VITALS^Device vitals|||{sent_at}",
    ]
    for i, (code, name, value, unit, when, device, vt) in enumerate(obx, 1):
        segs.append(f"OBX|{i}|{vt}|{code}^{name}^MDC||{value}|{unit}^{unit}^UCUM|||||F|||{when}||||{device}")
    return "\r".join(segs)
