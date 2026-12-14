"""Unit tests for the pytest plugin's DUT node selection. No PipeWire needed."""

from __future__ import annotations

import subprocess

import pytest

from audiomock import pytest_plugin
from audiomock.pytest_plugin import host_node_name, resolve_node_name, select_dut_node


class _Config:
    def __init__(self, node=None, host=None, prefix=None, ini_prefix="dut-"):
        self._opts = {"--audiomock-node": node, "--host": host,
                      "--audiomock-node-prefix": prefix}
        self._ini = {"audiomock_node_prefix": ini_prefix}

    def getoption(self, name, default=None):
        value = self._opts.get(name)
        return default if value is None else value

    def getini(self, name):
        return self._ini[name]


def test_host_node_name():
    assert host_node_name("board-0001.local") == "dut-board-0001"
    assert host_node_name("dut-alphaq") == "dut-alphaq"


def test_select_prefers_the_host_derived_node():
    nodes = ["dut-alphaq", "dut-board-0032"]
    assert select_dut_node("board-0032.local", nodes) == "dut-board-0032"


def test_select_falls_back_to_the_single_running_node():
    assert select_dut_node("board-0032.local", ["dut-alphaq"]) == "dut-alphaq"
    assert select_dut_node(None, ["dut-alphaq"]) == "dut-alphaq"


def test_select_fails_listing_candidates_when_ambiguous():
    with pytest.raises(LookupError) as exc:
        select_dut_node("board-0032.local", ["dut-alphaq", "dut-betaq"])
    message = str(exc.value)
    assert "dut-alphaq, dut-betaq" in message
    assert "dut-board-0032" in message
    assert "--audiomock-node" in message


def test_select_fails_when_nothing_is_running():
    with pytest.raises(LookupError, match="no dut-\\* PipeWire node"):
        select_dut_node("board-0032.local", [])


def test_list_dut_nodes_parses_pw_link_ports(monkeypatch):
    listings = {
        "-o": "dut-alphaq:output_FL\ndut-alphaq:output_FR\ndut_alphaq_src:capture_FL\n"
              "alsa_output.pci:monitor_FL\ndut-betaq:monitor_FL\n",
        "-i": "dut-alphaq:input_FL\ndut_alphaq_sink:playback_FL\n",
    }

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout=listings[argv[1]], stderr="")

    monkeypatch.setattr(pytest_plugin.subprocess, "run", fake_run)
    assert pytest_plugin.list_dut_nodes() == ["dut-alphaq", "dut-betaq"]


def test_list_dut_nodes_raises_without_pw_link(monkeypatch):
    def fake_run(argv, **kwargs):
        raise FileNotFoundError("pw-link")

    monkeypatch.setattr(pytest_plugin.subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="pw-link"):
        pytest_plugin.list_dut_nodes()


def test_explicit_option_wins_without_listing(monkeypatch):
    def boom():
        raise AssertionError("must not enumerate nodes when --audiomock-node is set")

    monkeypatch.setattr(pytest_plugin, "list_dut_nodes", boom)
    config = _Config(node="dut-vm01", host="board-0032.local")
    assert resolve_node_name(config) == "dut-vm01"


def test_default_uses_the_running_node(monkeypatch):
    monkeypatch.setattr(pytest_plugin, "list_dut_nodes", lambda prefix: ["dut-alphaq"])
    assert resolve_node_name(_Config(host="board-0032.local")) == "dut-alphaq"


def test_default_fails_the_test_when_ambiguous(monkeypatch):
    monkeypatch.setattr(pytest_plugin, "list_dut_nodes",
                        lambda prefix: ["dut-alphaq", "dut-betaq"])
    with pytest.raises(pytest.fail.Exception, match="--audiomock-node"):
        resolve_node_name(_Config(host="board-0032.local"))


def test_custom_prefix_from_ini_and_option(monkeypatch):
    seen = []

    def fake_list(prefix):
        seen.append(prefix)
        return ["lab-alphaq", "lab-board-0032"]

    monkeypatch.setattr(pytest_plugin, "list_dut_nodes", fake_list)
    assert resolve_node_name(
        _Config(host="board-0032.local", ini_prefix="lab-")) == "lab-board-0032"
    assert resolve_node_name(
        _Config(host="board-0032.local", prefix="lab-", ini_prefix="other-")) == "lab-board-0032"
    assert seen == ["lab-", "lab-"]


def test_host_node_name_with_custom_prefix():
    assert host_node_name("board-0001.local", "lab-") == "lab-board-0001"
    assert select_dut_node(None, ["lab-x"], "lab-") == "lab-x"
