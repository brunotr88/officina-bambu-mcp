"""Every parameter of Bambu Studio: name, explanation, page, type, limits, choices and default.

Bambu Studio describes its parameters only in its source code (PrintConfig.cpp, Preset.cpp, Tab.cpp), which is public.
The catalog is built from the source of the *installed* version, downloaded once from GitHub and kept in the user's
cache; nothing of it ships with this package. Names in other languages come from the installed program's translations.
Without the catalog (no network the first time) everything else works, only names, limits and choices are not known.
"""
import gettext
import http.client
import json
import os
import re
import time
import urllib.request
from functools import lru_cache

from . import studio

REPO = "https://raw.githubusercontent.com/bambulab/BambuStudio/{tag}/src/{path}"
FILES = {"config": "libslic3r/PrintConfig.cpp", "preset": "libslic3r/Preset.cpp", "tab": "slic3r/GUI/Tab.cpp"}
FORMAT = 2                                        # of the cached file
MODES = {"comSimple": "simple", "comAdvanced": "advanced", "comDevelop": "developer", "comExpert": "advanced"}
KINDS = {"s_Preset_print_options": "process", "s_Preset_filament_options": "filament",
         "s_Preset_machine_limits_options": "machine", "s_Preset_printer_options": "machine"}
TAB_CLASSES = {"TabPrint": "process", "TabFilament": "filament", "TabPrinter": "machine"}
# not settings of a print: links between presets, and access data of print servers
HIDDEN = {"inherits", "compatible_printers", "compatible_printers_condition", "compatible_prints",
          "compatible_prints_condition", "printhost_apikey", "printhost_password", "printhost_user", "printhost_cafile"}
_STR = r'"((?:[^"\\]|\\.)*)"'


class CatalogError(RuntimeError):
    pass


FEWEST = 300                                      # parameters: with fewer the source was not understood
RETRY_S = 600.0                                   # after a failed download, before trying again
_failed = {"at": -RETRY_S, "why": ""}


# ---------------------------------------------------------------- reading the source
def _clean(src):
    """Without comments (strings are kept) and without the branches of '#if 0'."""
    src = re.sub(r'("(?:[^"\\\n]|\\.)*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", src, flags=re.S)
    return re.sub(r"^#if 0\b.*?^#endif[^\n]*$", "", src, flags=re.S | re.M)


def _text(expr):
    """The text of a C++ expression made of string literals, or None."""
    parts = re.findall(_STR, expr)
    if not parts:
        return None
    return "".join(parts).replace('\\"', '"').replace("\\n", "\n").replace("\\t", " ").replace("\\\\", "\\")


def _number(expr, names):
    expr = names.get(expr.strip(), expr.strip())
    try:
        return float(str(expr).rstrip("f"))
    except ValueError:
        return None


def _default(expr, enums):
    """The default value written the way Bambu Studio writes it in a project, or None when it is not plain."""
    m = re.match(r"new\s+(ConfigOption\w+)\s*(?:<\s*(\w+)\s*>)?\s*[({](.*)[)}]\s*$", expr.strip(), re.S)
    if not m:
        return None
    kind, _, body = m.group(1), m.group(2), m.group(3).strip().strip("{}").strip()
    if "FloatOrPercent" in kind or "FloatsOrPercents" in kind:
        body = re.sub(r"FloatOrPercent\s*[({]([^)}]*)[)}]", r"\1", body)
        val = [x.strip() for x in body.strip("{} ").split(",") if x.strip()]
        if not val:
            return None
        return val[0].rstrip("f") + ("%" if len(val) > 1 and val[1] == "true" else "")
    if "Enum" in kind:
        return enums.get(body.split("::")[-1].split(",")[0].strip())
    if "String" in kind:
        return _text(body) or ""
    first = body.split(",")[0].strip().strip("{}").rstrip("f")
    if "Bool" in kind:
        return {"true": "1", "false": "0", "1": "1", "0": "0"}.get(first)
    if not re.fullmatch(r"-?\d*\.?\d*", first) or first in ("", "-", "."):
        return None
    return first + ("%" if "Percent" in kind else "")


def parse(config, preset="", tab=""):
    """{key: description} from the text of the three source files."""
    config = _clean(config)
    names = dict(re.findall(r"(?:const(?:expr)?)\s+(?:static\s+)?(?:int|float|double)\s+(\w+)\s*=\s*([-\d.]+f?)\s*;", config))
    names.update(re.findall(r"#define\s+(\w+)\s+([-\d.]+)\s*$", config, re.M))
    enums = {}                                    # C++ name of a choice -> the text Bambu Studio writes
    for text, ident in re.findall(r"\{\s*" + _STR + r"\s*,\s*(?:int\s*\(\s*)?(?:\w+::)*(\w+)\s*\)?\s*\}", config):
        enums.setdefault(ident, text)
    out = {}
    variables = dict(re.findall(r'(\w+)\s*=\s*def\s*=\s*(?:this->)?add(?:_nullable)?\(\s*"(\w+)"', config))
    heads = list(re.finditer(r'(?:this->)?add(_nullable)?\(\s*"(\w+)"\s*,\s*(co\w+)\s*\)\s*;', config))
    for i, h in enumerate(heads):
        block = config[h.end():heads[i + 1].start() if i + 1 < len(heads) else h.end() + 6000]
        # the block of the last parameter of a function ends with the function
        end = re.search(r"^\}", block, re.M)
        block = block[:end.start()] if end else block
        d = {"type": h.group(3)[2:]}
        fields = {}
        for name, expr in re.findall(r"def->(\w+)\s*=\s*((?:" + _STR.replace("(", "(?:", 1) + r"|[^;\"])*);", block):
            fields.setdefault(name, expr)
        for name in ("label", "full_label", "category", "tooltip", "sidetext"):
            t = _text(fields[name]) if name in fields else None
            if t:
                d[{"sidetext": "unit"}.get(name, name)] = t
        for name in ("min", "max"):
            v = _number(fields[name], names) if name in fields else None
            if v is not None:
                d[name] = v
        d["mode"] = MODES.get(fields.get("mode", "comSimple").strip(), "simple")
        if h.group(1) or fields.get("nullable", "").strip() == "true":
            d["nullable"] = True
        if fields.get("readonly", "").strip() == "true":
            d["readonly"] = True
        values = re.findall(r"def->enum_values\s*\.\s*(?:push|emplace)_back\(\s*" + _STR, block)
        labels = re.findall(r"def->enum_labels\s*\.\s*(?:push|emplace)_back\(\s*(?:L\(\s*)?" + _STR, block)
        if not values and "enum_values" in fields:
            values = re.findall(_STR, fields["enum_values"])
        if not labels and "enum_labels" in fields:
            labels = re.findall(_STR, fields["enum_labels"])
        if not values:                            # the same choices as another parameter
            m = re.search(r"def->enum_values\s*=\s*(\w+)->enum_values", block)
            d.update({"choices": out[variables[m.group(1)]]["choices"]} if m and variables.get(m.group(1)) in out else {})
        if values:
            d["choices"] = [[v, labels[k] if len(labels) == len(values) else v] for k, v in enumerate(values)]
        m = re.search(r"def->set_default_value\((.*?)\)\s*;", block, re.S)
        default = _default(m.group(1), enums) if m else None
        if default is not None:
            d["default"] = default
        old = out.get(h.group(2))
        if old is None or len(d) > len(old):      # some keys are declared again for other technologies
            out[h.group(2)] = d
    # limits per axis are added in a loop, over names made of two pieces
    for what, unit in (("speed", "mm/s"), ("acceleration", "mm/s²"), ("jerk", "mm/s")):
        for axis in "xyze":
            out.setdefault(f"machine_max_{what}_{axis}", {
                "type": "Floats", "label": f"Maximum {what} {axis.upper()}", "category": "Machine limits", "unit": unit,
                "min": 0.0, "mode": "simple", "nullable": True})
    preset = _clean(preset)
    for var, kind in KINDS.items():
        m = re.search(r"\b" + var + r"\s*(?:=\s*)?\{(.*?)\n?\}\s*;", preset, re.S)
        for key in re.findall(_STR, m.group(1)) if m else []:
            d = out.setdefault(key, {"type": "unknown", "mode": "advanced"})
            d.setdefault("kind", kind)
            base = out.get(key[len("filament_"):]) if key.startswith("filament_") else None
            if d["type"] == "unknown" and base:   # a filament's own value for a printer or process parameter
                d.update({k: v for k, v in base.items() if k not in ("kind", "page", "group", "default")},
                         nullable=True, overrides=key[len("filament_"):])
    page = group = kind = None
    pieces = (r"^\w[\w:<>*& ]*\b(Tab\w+)::\w+\(", r"add_options_page\(\s*(?:L\()?\s*" + _STR,
              r"new_optgroup\(\s*(?:L\()?\s*" + _STR,
              r"(?:append_\w+|create_single_option_line|get_option)\(\s*(?:optgroup\s*,\s*)?" + _STR)
    for m in re.finditer("|".join(pieces), _clean(tab), re.M):
        if m.group(1):
            kind, page, group = TAB_CLASSES.get(m.group(1)), None, None
        elif m.group(2) is not None:
            page, group = m.group(2), None
        elif m.group(3) is not None:
            group = m.group(3)
        elif kind and page and out.get(m.group(4), {}).get("kind") == kind:
            out[m.group(4)].setdefault("page", page)
            if group:
                out[m.group(4)].setdefault("group", group)
    return {k: v for k, v in out.items() if k not in HIDDEN}


# ---------------------------------------------------------------- cache
def _tag():
    v = (studio.version() or "").strip()
    m = re.fullmatch(r"0*(\d+)\.0*(\d+)\.0*(\d+)\.0*(\d+)", v)
    return "v" + ".".join(f"{int(x):02d}" for x in m.groups()) if m else None


def _download(tag):
    out = {}
    for name, path in FILES.items():
        with urllib.request.urlopen(REPO.format(tag=tag, path=path), timeout=30) as r:
            out[name] = r.read().decode("utf-8", "replace")
    return out


@lru_cache(maxsize=1)
def load():
    """{"version": tag, "parameters": {key: description}}. Raises CatalogError when it cannot be built."""
    tag = _tag()
    path = os.path.join(studio.cache_dir(), f"parameters-{tag or 'master'}.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data["format"] == FORMAT and isinstance(data["parameters"], dict) and len(data["parameters"]) >= FEWEST:
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if os.environ.get("UBMCP_CATALOG", "").lower() in ("off", "false", "0"):
        raise CatalogError("the parameter descriptions are turned off (UBMCP_CATALOG)")
    if time.monotonic() - _failed["at"] < RETRY_S:
        raise CatalogError(_failed["why"])
    error = None
    for t in [tag, "master"] if tag else ["master"]:
        try:
            src = _download(t)
            params = parse(src["config"], src["preset"], src["tab"])
        except (OSError, http.client.HTTPException, ValueError, LookupError, AttributeError) as e:
            error = e
            continue
        if len(params) < FEWEST:
            error = f"the source of version {t} was not understood"
            continue
        data = {"format": FORMAT, "version": t, "parameters": params}
        if t == tag or not tag:
            try:
                os.makedirs(studio.cache_dir(), exist_ok=True)
                tmp = f"{path}.{os.getpid()}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                os.replace(tmp, path)
            except OSError:
                pass                              # only slower: it is downloaded again next time
        return data
    _failed.update(at=time.monotonic(), why=f"the parameter descriptions could not be downloaded from GitHub ({error})")
    raise CatalogError(_failed["why"])


def parameters():
    return load()["parameters"]


def get(key):
    """Description of a parameter, or None when it is unknown or the catalog is not available."""
    try:
        return parameters().get(key)
    except CatalogError:
        return None


# ---------------------------------------------------------------- language
_app_language = {"at": -1e9, "is": "en"}


def language():
    lang = os.environ.get("UBMCP_LANGUAGE")
    if not lang:
        if time.monotonic() - _app_language["at"] > 30:       # asked for every text: not read from disk every time
            _app_language.update({"at": time.monotonic(), "is": studio.app_config().get("app", {}).get("language") or "en"})
        lang = _app_language["is"]
    return str(lang).replace("-", "_")


@lru_cache(maxsize=4)
def _translations(lang):
    res = studio.resources_dir()
    for name in (lang, lang.split("_")[0]):
        path = os.path.join(res or "", "i18n", name, "BambuStudio.mo")
        if res and os.path.isfile(path):
            with open(path, "rb") as f:
                return gettext.GNUTranslations(f)
    return gettext.NullTranslations()


def tr(text):
    return _translations(language()).gettext(text) if text else text


def describe(key, d, full=False):
    """What to show of a parameter: short for lists, with everything when full."""
    out = {"key": key, "name": tr(d.get("full_label") or d.get("label")) or key}
    if d.get("kind"):
        out["kind"] = d["kind"]
    where = [tr(x) for x in (d.get("page"), d.get("group")) if x]
    if where:
        out["where"] = " > ".join(where)
    if d.get("unit"):
        out["unit"] = tr(d["unit"])
    if not full:
        return out
    out.update(type=d["type"], level=d["mode"])
    if d.get("tooltip"):
        out["explanation"] = tr(d["tooltip"])
    out.update({k: d[k] for k in ("min", "max", "default", "nullable", "readonly", "overrides") if k in d})
    if d.get("choices"):
        out["choices"] = {v: tr(label) for v, label in d["choices"]}
    return out


def search(query="", kind="", page=""):
    """[(key, description)]: every word of the query in the key, the name (any language) or the explanation;
    matches in the key or in the name first."""
    words = [w.lower() for w in query.replace("_", " ").split()]
    hits = []
    for key, d in parameters().items():
        if kind and d.get("kind") != kind:
            continue
        place = " ".join(filter(None, (d.get("page"), d.get("group"), tr(d.get("page")), tr(d.get("group"))))).lower()
        if page and page.lower() not in place:
            continue
        label = d.get("full_label") or d.get("label") or ""
        name = f"{key.replace('_', ' ')} {label} {tr(label)}".lower()
        if words and not all(w in name for w in words):
            rest = f"{name} {place} {d.get('tooltip', '')} {tr(d.get('tooltip', ''))}".lower()
            if not all(w in rest for w in words):
                continue
            hits.append((1, key, d))
        else:
            hits.append((0, key, d))
    hits.sort(key=lambda h: (h[0], not h[2].get("page"), h[1]) if words else (0, not h[2].get("page"), h[1]))
    return [(k, d) for _, k, d in hits]


# ---------------------------------------------------------------- checking a value
def check(key, value):
    """The value as Bambu Studio writes it. ValueError, with what is accepted, when it is wrong. A key or a limit
    the catalog does not know is not an error here."""
    d = get(key)
    if isinstance(value, (list, dict, tuple)) or value is None:
        raise ValueError(f"'{key}' takes one value, not {type(value).__name__}")
    value = {True: "1", False: "0"}.get(value, value) if isinstance(value, bool) else value
    value = f"{value:g}" if isinstance(value, float) else str(value)
    if d is None:
        return value
    if d.get("readonly"):
        raise ValueError(f"'{key}' is read-only in Bambu Studio")
    if value == "nil":
        if d.get("nullable"):
            return value
        raise ValueError(f"'{key}' cannot be empty (nil)")
    kind = d["type"]
    if kind.startswith("Enum") and d.get("choices"):
        for v, label in d["choices"]:
            if value.lower() in (v.lower(), label.lower(), tr(label).lower()):
                return v
        raise ValueError(f"'{key}' cannot be '{value}'. Choices: " + ", ".join(v for v, _ in d["choices"]))
    if kind.startswith("Bool"):
        v = {"1": "1", "0": "0", "true": "1", "false": "0", "yes": "1", "no": "0", "on": "1", "off": "0"}.get(value.lower())
        if v is None:
            raise ValueError(f"'{key}' is on or off: 1 or 0, not '{value}'")
        return v
    if kind.startswith(("Int", "Float", "Percent")):
        percent = value.strip().endswith("%")
        if percent and "Percent" not in kind:
            raise ValueError(f"'{key}' is a number{' in ' + d['unit'] if d.get('unit') else ''}, not a percentage")
        plain = re.fullmatch(r"([+-]?(?:\d+\.?\d*|\.\d+))%?", value.strip())
        x = float(plain.group(1)) if plain else 0.0
        if not plain:
            raise ValueError(f"'{key}' must be a number, not '{value}'")
        if kind.startswith("Int") and x != int(x):
            raise ValueError(f"'{key}' must be a whole number, not '{value}'")
        both = kind.startswith("Float") and "Percent" in kind       # limits are for one of the two forms: not checked
        if not both and ("min" in d and x < d["min"] or "max" in d and x > d["max"]):
            raise ValueError(f"'{key}' = {value} is outside Bambu Studio's limits "
                             f"({d.get('min', '-')} to {d.get('max', '-')}{' ' + d['unit'] if d.get('unit') else ''})")
        if kind.startswith("Percent") and not percent:
            return f"{x:g}%"
        return value.strip()
    return value
