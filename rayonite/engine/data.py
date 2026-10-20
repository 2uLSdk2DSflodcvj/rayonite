"""Structured data: JSON, YAML, TOML, XML."""

from __future__ import annotations

import json
from pathlib import Path

from rayonite import filetypes
from rayonite.engine.base import Context, EngineError, Result
from rayonite.engine.documents import read_text_file
from rayonite.i18n import _

TARGETS = ["json", "yaml", "csv", "xlsx"]


def targets_for(path: Path) -> list[str]:
    own = filetypes.normalized_format(path)
    if own == "xml":
        return ["json", "yaml"]
    return [t for t in TARGETS if t != own]


def load(src: Path):
    ext = filetypes.normalized_format(src)
    text = read_text_file(src)
    try:
        if ext == "json":
            return json.loads(text)
        if ext == "yaml":
            import yaml

            return yaml.safe_load(text)
        if ext == "toml":
            import tomllib

            return tomllib.loads(text)
        if ext == "xml":
            import xml.etree.ElementTree as ET

            if "<!ENTITY" in text:
                # Entity declarations are never needed for data files; refuse them (XXE / billion laughs).
                raise EngineError(_("XML files with entity declarations are not supported."))
            root = ET.fromstring(text.encode("utf-8"))
            return {_tag(root.tag): _xml_to_obj(root)}
    except EngineError:
        raise
    except Exception as exc:
        raise EngineError(_("This file could not be parsed.") + f"\n{exc}")
    raise EngineError(_("Unsupported data format."))


def _tag(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _xml_to_obj(el):
    children = list(el)
    attrs = {f"@{_tag(k)}": v for k, v in el.attrib.items()}
    text = (el.text or "").strip()
    if not children:
        if attrs:
            if text:
                attrs["#text"] = text
            return attrs
        return text
    obj: dict = dict(attrs)
    for child in children:
        key = _tag(child.tag)
        value = _xml_to_obj(child)
        if key in obj:
            if not isinstance(obj[key], list):
                obj[key] = [obj[key]]
            obj[key].append(value)
        else:
            obj[key] = value
    # Mixed content ("<p>Hello <b>world</b> and goodbye</p>"): keep the text around the children too.
    texts = [t.strip() for t in (el.text, *(child.tail for child in children)) if t and t.strip()]
    if texts:
        obj["#text"] = " ".join(texts)
    return obj


def convert(ctx: Context, src: Path, target: str) -> Result:
    data = load(src)
    target = target.lower()
    out = ctx.out(src, target)
    if target == "json":
        out.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    elif target == "yaml":
        import yaml

        out.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    elif target in ("csv", "xlsx"):
        from rayonite.engine import sheets

        rows = sheets.json_to_rows(data)
        if target == "csv":
            sheets.write_delimited(rows, out, ",")
        else:
            sheets.write_xlsx([(filetypes.stem(src)[:31], rows)], out)
    else:
        raise EngineError(_("Unsupported conversion."))
    return Result([out])
