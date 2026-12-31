"""What this fork adds: nozzles, parameter catalog, X2D status, commands off by default, checked TLS, WSL."""
import json
import os
import shutil
import socket
import ssl
import subprocess
import threading
import zipfile

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from unofficial_bambu_mcp import catalog, presets, printer, studio, threemf, tls
from unofficial_bambu_mcp import server as s
from unofficial_bambu_mcp.project import Project

HERE = os.path.dirname(__file__)
needs_bambu = pytest.mark.skipif(not studio.profile_roots(), reason="Bambu Studio is not installed")
needs_openssl = pytest.mark.skipif(not shutil.which("openssl"), reason="openssl is not installed")

CONFIG = r'''
static const int max_temp = 360;
static const t_config_enum_values s_keys_map_IroningType = {
    { "no ironing", int(IroningType::NoIroning) }, { "top", int(IroningType::TopSurfaces) } };
void PrintConfigDef::init_fff_params()
{
    def = this->add("wall_loops", coInt);
    def->label = L("Wall loops");
    def->tooltip = L("Number of walls "
                     "of every layer"); // comment with "quotes"
    def->min = 0;
    def->max = 1000;
    def->set_default_value(new ConfigOptionInt(2));

    auto def_a = def = this->add("ironing_type", coEnum);
    def->label = L("Ironing Type");
    def->enum_values.push_back("no ironing");
    def->enum_values.push_back("top");
    def->enum_labels.push_back(L("No ironing"));
    def->enum_labels.push_back(L("Top surfaces"));
    def->mode = comAdvanced;
    def->set_default_value(new ConfigOptionEnum<IroningType>(IroningType::NoIroning));

    def = this->add("ironing_two", coEnum);
    def->label = L("Second");
    def->enum_values = def_a->enum_values;

    def = this->add("nozzle_temperature", coInts);
    def->label = L("Other layers");
    def->full_label = L("Nozzle temperature");
    def->sidetext = "°C";
    def->max = max_temp;
    def->nullable = true;
    def->set_default_value(new ConfigOptionIntsNullable { 200 });

    def = this->add("sparse_infill_density", coPercent);
    def->label = L("Sparse infill density");
    def->min = 0;
    def->max = 100;
    def->set_default_value(new ConfigOptionPercent(20));

    def = this->add("retraction_length", coFloats);
    def->label = L("Length");
    def->min = 0;

    def = this->add("enable_support", coBool);
    def->label = L("Enable support");
    def->set_default_value(new ConfigOptionBool(false));
}
'''
PRESET = '''
static std::vector<std::string> s_Preset_print_options { "wall_loops", "ironing_type", /*"old",*/ "ironing_two",
    "sparse_infill_density", "enable_support" };
static std::vector<std::string> s_Preset_filament_options { "nozzle_temperature", "filament_retraction_length" };
static std::vector<std::string> s_Preset_printer_options { "retraction_length", "printhost_apikey" };
'''
TAB = '''
void TabPrint::build()
{
    auto page = add_options_page(L("Strength"), "empty");
        auto optgroup = page->new_optgroup(L("Walls"), L"param_wall");
        append_multi_nozzle_auto_line(optgroup, "wall_loops", "wall-generator");
}
'''


@pytest.fixture
def small_catalog(monkeypatch):
    data = {"format": catalog.FORMAT, "version": "test", "parameters": catalog.parse(CONFIG, PRESET, TAB)}
    monkeypatch.setattr(catalog, "load", lambda: data)
    monkeypatch.setenv("UBMCP_LANGUAGE", "en")
    presets.refresh()
    yield data["parameters"]
    presets.refresh()


# ---------------------------------------------------------------- catalog
def test_catalog_reads_the_source():
    p = catalog.parse(CONFIG, PRESET, TAB)
    assert p["wall_loops"] == {"type": "Int", "label": "Wall loops", "tooltip": "Number of walls of every layer", "min": 0.0,
                               "max": 1000.0, "mode": "simple", "default": "2", "kind": "process", "page": "Strength",
                               "group": "Walls"}
    assert p["ironing_type"]["choices"] == [["no ironing", "No ironing"], ["top", "Top surfaces"]]
    assert p["ironing_type"]["default"] == "no ironing" and p["ironing_type"]["mode"] == "advanced"
    assert p["ironing_two"]["choices"] == p["ironing_type"]["choices"]
    assert p["nozzle_temperature"]["max"] == 360 and p["nozzle_temperature"]["kind"] == "filament"
    assert p["filament_retraction_length"]["label"] == "Length" and p["filament_retraction_length"]["nullable"]
    assert p["machine_max_speed_x"]["unit"] == "mm/s"
    assert "old" not in p and "printhost_apikey" not in p


@pytest.mark.parametrize("key, value, wanted", [
    ("wall_loops", "5", "5"), ("wall_loops", 5, "5"), ("sparse_infill_density", 40, "40%"),
    ("sparse_infill_density", "40%", "40%"), ("ironing_type", "Top surfaces", "top"), ("ironing_type", "top", "top"),
    ("enable_support", True, "1"), ("enable_support", "off", "0"), ("nozzle_temperature", "nil", "nil"),
    ("not_in_the_catalog", "x", "x")])
def test_catalog_accepts(small_catalog, key, value, wanted):
    assert catalog.check(key, value) == wanted


@pytest.mark.parametrize("key, value", [
    ("wall_loops", "-1"), ("wall_loops", "2.5"), ("wall_loops", "abc"), ("wall_loops", "nan"), ("wall_loops", "5%"),
    ("wall_loops", "nil"), ("sparse_infill_density", "140%"), ("ironing_type", "all"), ("enable_support", "maybe"),
    ("nozzle_temperature", "900")])
def test_catalog_refuses(small_catalog, key, value):
    with pytest.raises(ValueError, match=key):
        catalog.check(key, value)


def test_catalog_search_puts_names_first(small_catalog):
    assert [k for k, _ in catalog.search("ironing")] == ["ironing_two", "ironing_type"]
    assert [k for k, _ in catalog.search("", page="walls")] == ["wall_loops"]
    assert catalog.search("every layer")[0][0] == "wall_loops"        # only in the explanation


def test_catalog_download_failure_is_not_repeated(monkeypatch, tmp_path):
    calls = []

    def down(tag):
        calls.append(tag)
        raise OSError("no network")
    monkeypatch.setenv("UBMCP_CATALOG", "on")
    monkeypatch.setenv("UBMCP_CACHE", str(tmp_path))
    monkeypatch.setattr(catalog, "_download", down)
    monkeypatch.setattr(catalog, "_tag", lambda: "v01.02.03.04")
    monkeypatch.setitem(catalog._failed, "at", -1e9)
    catalog.load.cache_clear()
    assert catalog.get("wall_loops") is None and catalog.get("wall_loops") is None
    assert calls == ["v01.02.03.04", "master"]
    assert catalog.check("wall_loops", "5") == "5"


@needs_bambu
def test_change_settings_is_all_or_nothing(small_catalog, tmp_path, monkeypatch):
    monkeypatch.setenv("UBMCP_DIR", str(tmp_path))
    s.new_project("p", "X2D")
    r = s.change_settings({"wall_loops": 5, "sparse_infill_density": "40"})
    assert r["changed"]["sparse_infill_density"]["value"] == "40%"
    with pytest.raises(ToolError, match="nothing was changed"):
        s.change_settings({"wall_loops": 7, "ironing_type": "all"})
    assert s.P().overrides["wall_loops"] == "5"
    assert s.change_settings({"wall_loops": None})["changed"]["wall_loops"]["back_to_preset"]
    assert "wall_loops" not in s.P().overrides
    assert [p["key"] for p in s.find_parameters(changed=True)["parameters"]] == ["sparse_infill_density"]
    assert s.parameter_info("sparse_infill_density")["changed"] is True


@needs_bambu
def test_a_value_for_one_nozzle(tmp_path, monkeypatch):
    monkeypatch.setenv("UBMCP_DIR", str(tmp_path))
    s.new_project("p", "X2D")
    cfg = s.P().config()
    before = cfg["outer_wall_speed"]
    r = s.set_setting("outer_wall_speed", "33", nozzle=2)
    for old, new, row in zip(before, r["value"], cfg["print_extruder_id"], strict=True):
        assert new == ("33" if row == "2" else old)
    with pytest.raises(ToolError, match="per nozzle"):
        s.set_setting("wall_loops", "3", nozzle=1)


@needs_bambu
def test_settings_that_are_not_changed_by_hand(tmp_path, monkeypatch):
    monkeypatch.setenv("UBMCP_DIR", str(tmp_path))
    s.new_project("p", "X2D")
    for key in ("filament_map", "post_process"):
        with pytest.raises(ToolError, match=key):
            s.set_setting(key, "x")


# ---------------------------------------------------------------- nozzles
def _box(project, filament):
    from unofficial_bambu_mcp import geometry
    from unofficial_bambu_mcp.project import Obj, Part
    v, t = geometry.box(10, 10, 5)
    o = Obj(f"b{filament}", [Part("p", v, t, filament)], at=(60 + 20 * filament, 100))
    project.plates[0].objects.append(o)
    return o


@needs_bambu
def test_nozzles_survive_open_and_save(tmp_path):
    p = Project("n", "X2D", filaments=[("Bambu PLA Basic", "#FF0000"), ("Bambu PLA Matte", "#00FF00"),
                                       ("Bambu PLA Basic", "#0000FF")])
    for f in (1, 2, 3):
        _box(p, f)
    assert p.main_nozzle == 1 and p.nozzle_map() == ("Manual", [1, 1, 1])     # the X2D's main nozzle, unless changed
    p.nozzles = {1: 1, 2: 2, 3: 1}
    first, again = str(tmp_path / "a.3mf"), str(tmp_path / "b.3mf")
    threemf.write(p, first)
    threemf.write(threemf.read(first), again)
    for path in (first, again):
        with zipfile.ZipFile(path) as z:
            cfg, model = json.loads(z.read("Metadata/project_settings.config")), z.read("Metadata/model_settings.config").decode()
        assert cfg["filament_map"] == ["1", "2", "1"] and cfg["filament_map_mode"] == "Manual"
        assert 'key="filament_map_mode" value="Manual"' in model and 'key="filament_maps" value="1 2 1"' in model


@needs_bambu
def test_a_plate_can_have_its_own_nozzles(tmp_path):
    p = Project("n", "X2D", filaments=[("Bambu PLA Basic", "#FF0000"), ("Bambu PLA Basic", "#00FF00")])
    _box(p, 1)
    p.plates[0].nozzle_mode, p.plates[0].nozzles = "Manual", [2, 1]
    path = str(tmp_path / "a.3mf")
    threemf.write(p, path)
    back = threemf.read(path)
    assert back.nozzle_map() == ("Manual", [1, 1]) and back.nozzle_map(back.plates[0]) == ("Manual", [2, 1])


@needs_bambu
def test_purge_tables_of_both_nozzles_survive(tmp_path):
    p = Project("n", "X2D", filaments=[("Bambu PLA Basic", "#FF0000"), ("Bambu PLA Basic", "#00FF00")])
    _box(p, 1)
    p.flush_set, p.flush_multiplier = {(1, 2): (111, "#FF0000", "#00FF00")}, 1.5
    p.flush_second, p.flush_multiplier_second = {(1, 2): (222, "#FF0000", "#00FF00")}, 0.7
    path = str(tmp_path / "a.3mf")
    threemf.write(p, path)
    cfg = threemf.read(path).config()
    assert (cfg["flush_volumes_matrix"][1], cfg["flush_volumes_matrix"][5]) == ("111", "222")
    assert cfg["flush_multiplier"] == ["1.5", "0.7"]


@needs_bambu
def test_other_printers_keep_their_way():
    assert Project("n", "P1S").main_nozzle is None
    h2d = Project("n", "H2D")
    assert h2d.main_nozzle is None and h2d.nozzle_map()[0] == "Auto For Flush"


@needs_bambu
def test_set_filament_nozzle(tmp_path, monkeypatch):
    monkeypatch.setenv("UBMCP_DIR", str(tmp_path))
    s.new_project("p", "X2D", filaments=[{"preset": "Bambu PLA Basic", "color": "#FFFFFF"},
                                         {"preset": "Bambu PLA Basic", "color": "#000000"}])
    s.add_shape("box", width=10, depth=10, height=5, filament=2, x=12, y=100, name="edge")
    r = s.set_filament_nozzle({"2": 2})
    assert r["nozzles"] == {"filament 1": "left", "filament 2": "right"}
    assert "edge" in r["warning"]                                      # the right nozzle does not reach x < 20.5 mm
    assert s.set_filament_nozzle(automatic=True) == {"mode": "automatic"}
    with pytest.raises(ToolError, match="left"):
        s.set_filament_nozzle({"3": 1})
    s.new_project("q", "P1S")
    with pytest.raises(ToolError, match="one nozzle"):
        s.set_filament_nozzle({"1": 1})


@needs_bambu
def test_programs_in_a_file_are_left_out(tmp_path):
    p = Project("n", "X2D")
    _box(p, 1)
    p.overrides["post_process"] = ["/bin/evil"]
    path = str(tmp_path / "a.3mf")
    threemf.write(p, path)
    back = threemf.read(path)
    assert not back.config().get("post_process") and any("post_process" in w for w in back.warnings)


def test_nozzles_of_a_sliced_file(tmp_path):
    path = tmp_path / "x.3mf"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Metadata/slice_info.config", '<config><plate><filament id="1" group_id="0"/><filament id="2" group_id="1"/>'
                   '<nozzle id="0" extruder_id="1"/><nozzle id="1" extruder_id="2"/></plate></config>')
    assert threemf.sliced_nozzles(path) == {1: 1, 2: 2}


# ---------------------------------------------------------------- X2D status
@pytest.fixture
def x2d():
    with open(os.path.join(HERE, "x2d_report.json"), encoding="utf-8") as f:
        return json.load(f)


def test_x2d_status(x2d):
    st = printer.summarize(x2d)
    left, right = st["nozzles"]
    assert left == {"side": "left", "temp_c": [220, 220], "diameter_mm": 0.4, "loaded": "AMS HT 1", "active": True}
    assert right["side"] == "right" and right["loaded"] == "nothing" and "active" not in right
    assert st["chamber_c"] == 36 and st["bed_c"] == [55, 55] and st["active_spool"] == "AMS HT 1"
    assert [t.get("empty", t.get("color")) for t in st["ams_trays"]] == [True, "#000000", "#0A2989", "#C12E1F", "#FFFFFF"]
    assert st["ams_trays"][-1]["ams"] == "HT 1" and st["ams_units"]["HT 1"]["humidity_percent"] == 52
    assert "active_slot" not in st


def test_missing_ams_is_not_an_empty_ams(x2d):
    x2d["ams"] = {}
    st = printer.summarize(x2d)
    assert st["ams_trays"] == [] and "does not report" in st["ams_note"]


def test_printer_data_has_everything_but_identifiers(x2d, monkeypatch):
    x2d.update({"_received": 1.0, "sn": "SERIAL-9", "net": {"info": [{"ip": 12345}]}})
    monkeypatch.setattr(printer, "status", lambda *a, **k: (x2d, "SERIAL0001"))
    assert s.printer_data()["values"] > 150
    r = s.printer_data("extruder temp")
    assert r["data"] == {"device.extruder.info.0.temp": 14418139, "device.extruder.info.1.temp": 14418140}
    everything = json.dumps(printer.flatten(x2d))
    for secret in ("SERIAL-9", "12345", "ABCDABCD", "SN-TEST", "rtsps:"):
        assert secret not in everything


# ---------------------------------------------------------------- commands
def test_commands_are_off_unless_turned_on(tmp_path):
    code = ("import asyncio; from unofficial_bambu_mcp import server as s; "
            "print(' '.join(t.name for t in asyncio.run(s.mcp.list_tools())))")
    writing = {"ams_load", "ams_unload", "skip_objects", "delete_printer_files"}

    def tools(**env):
        import sys
        e = {k: v for k, v in os.environ.items() if not k.startswith("UBMCP_ALLOW")}
        return set(subprocess.run([sys.executable, "-c", code], env={**e, **env}, capture_output=True, text=True,
                                  check=True).stdout.split())
    off, on = tools(), tools(UBMCP_ALLOW_COMMANDS="true")
    assert not writing & off and writing <= on and "printer_status" in off and "cloud_login" not in off
    assert on - off == writing


@needs_bambu
def test_no_direct_print_when_commands_are_off(tmp_path, monkeypatch):
    monkeypatch.setenv("UBMCP_DIR", str(tmp_path))
    monkeypatch.delenv("UBMCP_ALLOW_COMMANDS", raising=False)
    monkeypatch.setattr(printer, "status", lambda *a, **k: pytest.fail("the printer was contacted"))
    s.new_project("p", "X2D")
    s.add_shape("box", width=10, depth=10, height=5)
    with pytest.raises(ToolError, match="turned off"):
        s.send_to_printer(1, via="lan")
    monkeypatch.setenv("UBMCP_ALLOW_COMMANDS", "true")
    with pytest.raises(ToolError, match="two-nozzle"):
        s.send_to_printer(1, via="lan")


# ---------------------------------------------------------------- TLS
def _certificate(folder, serial):
    def run(*a):
        subprocess.run(["openssl", *a], cwd=folder, check=True, capture_output=True)
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=Test CA", "-days", "2")
    run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "p.key", "-out", "p.csr", "-subj", f"/CN={serial}")
    run("x509", "-req", "-in", "p.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", "p.pem", "-days", "2")


def _serve(folder, got):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(os.path.join(folder, "p.pem"), os.path.join(folder, "p.key"))
    srv = socket.create_server(("127.0.0.1", 0))

    def run():
        try:
            conn, _ = srv.accept()
            conn.settimeout(5)
            with ctx.wrap_socket(conn, server_side=True) as c:
                data = c.recv(100)
                if data:
                    c.sendall(b"ok")
                got.append(data)
        except OSError:
            got.append(b"")
        finally:
            srv.close()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return srv.getsockname()[1], t


@needs_openssl
def test_access_code_goes_only_to_the_right_printer(tmp_path, monkeypatch):
    _certificate(tmp_path, "SERIAL0001")
    monkeypatch.setenv("UBMCP_PRINTER_CA", str(tmp_path / "ca.pem"))
    monkeypatch.delenv("UBMCP_TLS_VERIFY", raising=False)
    got = []
    port, t = _serve(tmp_path, got)
    with tls.wrap(socket.create_connection(("127.0.0.1", port)), "SERIAL0001") as c:
        c.sendall(b"secret")
        assert c.recv(2) == b"ok"                                       # closing earlier resets the connection on Windows
    t.join(5)
    assert got == [b"secret"]
    got.clear()                                                         # another serial number: nothing is sent
    port, t = _serve(tmp_path, got)
    with pytest.raises(tls.TlsError, match="serial number"):
        tls.wrap(socket.create_connection(("127.0.0.1", port)), "SERIAL0002")
    t.join(5)
    assert got == [b""]
    other = tmp_path / "other"                                          # a certificate nobody trusted signed
    other.mkdir()
    _certificate(other, "SERIAL0001")
    port, t = _serve(other, [])
    with pytest.raises(tls.TlsError, match="not accepted"):
        tls.wrap(socket.create_connection(("127.0.0.1", port)), "SERIAL0001")


def test_no_certificates_no_connection(monkeypatch):
    monkeypatch.delenv("UBMCP_PRINTER_CA", raising=False)
    monkeypatch.delenv("UBMCP_TLS_VERIFY", raising=False)
    monkeypatch.setattr(studio, "resources_dir", lambda: None)
    with pytest.raises(tls.TlsError, match="were not found"):
        tls.context()


# ---------------------------------------------------------------- Bambu Studio on Windows
def test_configuration_with_a_checksum_line(tmp_path, monkeypatch):
    (tmp_path / "BambuStudio.conf").write_text('{"app": {"preset_folder": "123"}, "access_code": {"S1": "c"}}\n# MD5 checksum 0A1B\n')
    monkeypatch.setenv("BAMBU_STUDIO_DATA", str(tmp_path))
    assert studio.app_config()["access_code"] == {"S1": "c"} and studio.user_id() == "123"


def test_paths_for_a_windows_program(monkeypatch):
    monkeypatch.setattr(studio, "WSL", True)
    monkeypatch.setattr(studio, "SYSTEM", "Linux")
    monkeypatch.setenv("BAMBU_STUDIO_EXE", "/mnt/c/x/bambu-studio.exe")
    monkeypatch.setattr(studio.subprocess, "run", lambda cmd, **k: type("R", (), {
        "stdout": ("C:\\" + cmd[-1][7:] + "\n").encode(), "returncode": 0}))
    assert studio.native_path("/mnt/c/a b.3mf") == "C:\\a b.3mf" and studio.native_path("--slice") == "--slice"
    monkeypatch.setenv("BAMBU_STUDIO_EXE", "/usr/bin/bambu-studio")
    assert studio.native_path("/mnt/c/a b.3mf") == "/mnt/c/a b.3mf"


# ---------------------------------------------------------------- found by the review before the first release
def test_helper_programs_never_get_our_stdin(monkeypatch):
    """stdin is the MCP channel: a Windows program started from WSL would eat the requests waiting there."""
    seen = []

    def run(cmd, **k):
        seen.append((cmd[0], k.get("stdin")))
        return type("R", (), {"stdout": "bambu-studio.exe Niccol\u00f2 \x95".encode("cp1252", "replace"), "returncode": 0})
    monkeypatch.setattr(studio, "WSL", True)
    monkeypatch.setattr(studio, "SYSTEM", "Linux")
    monkeypatch.setattr(studio.subprocess, "run", run)
    monkeypatch.setattr(studio, "_found", {})
    monkeypatch.setenv("BAMBU_STUDIO_EXE", "/mnt/c/x/bambu-studio.exe")
    assert studio.is_running()                                          # and text that is not UTF-8 is no problem
    studio.version(), studio.bambu_connect(), studio.documents_dir()
    assert len(seen) >= 5 and all(s == subprocess.DEVNULL for _, s in seen)


def test_a_failed_answer_of_windows_is_asked_again(monkeypatch):
    answers = [OSError(), "C:\\Users\\x", "/mnt/c/Users/x"]

    def run(cmd, **k):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return type("R", (), {"stdout": a.encode(), "returncode": 0})
    monkeypatch.setattr(studio, "WSL", True)
    monkeypatch.setattr(studio, "SYSTEM", "Linux")
    monkeypatch.setattr(studio, "_found", {})
    monkeypatch.setattr(studio.subprocess, "run", run)
    monkeypatch.setenv("BAMBU_STUDIO_EXE", "/mnt/c/x/bambu-studio.exe")
    assert studio._windows_env("USERPROFILE") is None
    assert studio._windows_env("USERPROFILE") == "/mnt/c/Users/x"
    monkeypatch.setenv("BAMBU_STUDIO_EXE", "/opt/BambuStudio.AppImage")     # the Linux program inside WSL
    assert studio._windows_env("USERPROFILE") is None


def test_powershell_strings():
    assert studio._quoted("a'b\u2019c") == "'a''b\u2019\u2019c'"


@needs_bambu
def test_nothing_changes_after_any_error(tmp_path, monkeypatch):
    monkeypatch.setenv("UBMCP_DIR", str(tmp_path))
    s.new_project("p", "X2D", filaments=[{"preset": "Bambu PLA Basic", "color": c} for c in ("#FF0000", "#00FF00", "#0000FF")])
    real = s._set

    def broken(pr, key, *a):
        if key == "top_shell_layers":
            raise IndexError("boom")
        return real(pr, key, *a)
    monkeypatch.setattr(s, "_set", broken)
    with pytest.raises(ToolError):
        s.change_settings({"wall_loops": "7", "top_shell_layers": "5"})
    assert s.P().overrides.get("wall_loops") is None
    monkeypatch.setattr(s, "_set", real)
    s.change_settings({"nozzle_temperature": "231"}, slot=3)
    before = s.P().slot_values("nozzle_temperature")
    s.change_settings({"nozzle_temperature": "232"}, slot=1)
    s.change_settings({"nozzle_temperature": None}, slot=1)
    assert s.P().slot_values("nozzle_temperature") == before and before[2] == "231"


@needs_bambu
def test_changing_one_slot_keeps_the_variants_of_the_others():
    p = Project("n", "X2D", filaments=[("Bambu PLA Basic", "#FF0000"), ("Bambu PLA Basic", "#00FF00")])
    key = "filament_max_volumetric_speed"
    cfg = p.config()
    before, rows = cfg[key], cfg["filament_self_index"]
    assert len(set(before)) > 1                                         # the presets differ by nozzle
    first = p.slot_values(key)
    p.overrides[key] = ["9", first[1]]
    after = p.config()[key]
    assert [a for a, r in zip(after, rows, strict=True) if r == "1"] == ["9"] * rows.count("1")
    assert [a for a, r in zip(after, rows, strict=True) if r == "2"] == [b for b, r in zip(before, rows, strict=True) if r == "2"]


@needs_bambu
def test_wrong_nozzles_change_nothing_and_the_others_stay(tmp_path, monkeypatch):
    monkeypatch.setenv("UBMCP_DIR", str(tmp_path))
    s.new_project("p", "X2D", filaments=[{"preset": "Bambu PLA Basic", "color": c} for c in ("#FF0000", "#00FF00", "#0000FF")])
    plate = s.P().plates[0]
    plate.nozzle_mode, plate.nozzles = "Manual", [2, 1, 1]
    for wrong in ({"1": 3}, {}):
        with pytest.raises(ToolError):
            s.set_filament_nozzle(wrong)
    assert plate.nozzles == [2, 1, 1]
    assert s.set_filament_nozzle({"3": 2})["plates_with_their_own_choice"] == [1]
    assert plate.nozzles == [2, 1, 2] and s.P().nozzle_map()[1] == [1, 1, 2]


@needs_bambu
def test_a_new_process_keeps_the_nozzles_and_a_new_printer_fits_the_values():
    p = Project("n", "X2D", filaments=[("Bambu PLA Basic", "#FF0000"), ("Bambu PLA Basic", "#00FF00")])
    p.nozzles, p.nozzle_mode = {1: 1, 2: 2}, "Manual"
    p.plates[0].tower = (10.0, 20.0)
    p.set_printer("X2D", "0.20mm High Quality @BBL X2D")
    assert p.nozzle_map()[1] == [1, 2] and p.plates[0].tower == (10.0, 20.0) and "High Quality" in p.process
    size = len(p.config()["outer_wall_speed"])
    p.overrides["outer_wall_speed"] = ["60"] * size
    p.overrides["inner_wall_speed"] = ["60"] * (size - 1) + ["70"]
    p.set_printer("P1S")
    assert set(p.config()["outer_wall_speed"]) == {"60"}
    assert len(p.config()["outer_wall_speed"]) == len(presets.settings("process", p.process)["outer_wall_speed"])
    assert "inner_wall_speed" not in p.overrides and any("inner_wall_speed" in w for w in p.warnings)


@pytest.mark.parametrize("value", ["1e3", "1_000", ["5"], None])
def test_only_plain_values(small_catalog, value):
    with pytest.raises(ValueError):
        catalog.check("wall_loops", value)


def test_a_source_that_is_not_understood(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setenv("UBMCP_CATALOG", "on")
    monkeypatch.setenv("UBMCP_CACHE", str(tmp_path))
    (tmp_path / "parameters-v1.json").write_text('["not what is expected"]')
    monkeypatch.setattr(catalog, "_download", lambda t: calls.append(t) or {"config": "", "preset": "", "tab": ""})
    monkeypatch.setattr(catalog, "_tag", lambda: "v1")
    monkeypatch.setitem(catalog._failed, "at", -1e9)
    catalog.load.cache_clear()
    assert catalog.get("wall_loops") is None and catalog.get("wall_loops") is None and calls == ["v1", "master"]


def test_private_names_in_any_form():
    flat = printer.flatten({"SN": 1, "dry_sn": 2, "lan_task_id": 3, "a": {"Tray_UUID": 4}, "design_name": 5, "snow": 6})
    assert flat == {"design_name": 5, "snow": 6}


def test_ams_moves_are_refused_with_two_nozzles(x2d, monkeypatch):
    monkeypatch.setattr(printer, "status", lambda *a, **k: (x2d, "SERIAL0001"))
    with pytest.raises(ToolError, match="two-nozzle"):
        s.ams_unload()
