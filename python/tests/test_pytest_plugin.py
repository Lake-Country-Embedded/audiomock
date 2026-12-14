"""Unit tests for the pytest plugin's DUT node selection. No PipeWire needed."""

from __future__ import annotations

import subprocess

import pytest

from audiomock import pytest_plugin
from audiomock.pytest_plugin import host_node_name, resolve_node_name, select_dut_node


class _Config:
    def __init__(self, node=None, host=None):
        self._opts = {"--audiomock-node": node, "--host": host}

    def getoption(self, name, default=None):
        value = self._opts.get(name)
        return default if value is None else value


def test_host_node_name():
    assert host_node_name("vk-mps-xp-aabb01.local") == "vkdut-vk-mps-xp-aabb01"
    assert host_node_name("vkdut-alphaq") == "vkdut-alphaq"


def test_select_prefers_the_host_derived_node():
    nodes = ["vkdut-alphaq", "vkdut-vk-board-aaef32"]
    assert select_dut_node("vk-board-aaef32.local", nodes) == "vkdut-vk-board-aaef32"


def test_select_falls_back_to_the_single_running_node():
    assert select_dut_node("vk-board-aaef32.local", ["vkdut-alphaq"]) == "vkdut-alphaq"
    assert select_dut_node(None, ["vkdut-alphaq"]) == "vkdut-alphaq"


def test_select_fails_listing_candidates_when_ambiguous():
    with pytest.raises(LookupError) as exc:
        select_dut_node("vk-board-aaef32.local", ["vkdut-alphaq", "vkdut-betaq"])
    message = str(exc.value)
    assert "vkdut-alphaq, vkdut-betaq" in message
    assert "vkdut-vk-board-aaef32" in message
    assert "--audiomock-node" in message


def test_select_fails_when_nothing_is_running():
    with pytest.raises(LookupError, match="no vkdut-\\* PipeWire node"):
        select_dut_node("vk-board-aaef32.local", [])


def test_list_dut_nodes_parses_pw_link_ports(monkeypatch):
    listings = {
        "-o": "vkdut-alphaq:output_FL\nvkdut-alphaq:output_FR\nvkdut_alphaq_src:capture_FL\n"
              "alsa_output.pci:monitor_FL\nvkdut-betaq:monitor_FL\n",
        "-i": "vkdut-alphaq:input_FL\nvkdut_alphaq_sink:playback_FL\n",
    }

    def fake_run(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout=listings[argv[1]], stderr="")

    monkeypatch.setattr(pytest_plugin.subprocess, "run", fake_run)
    assert pytest_plugin.list_dut_nodes() == ["vkdut-alphaq", "vkdut-betaq"]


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
    config = _Config(node="vkdut-mps01", host="vk-board-aaef32.local")
    assert resolve_node_name(config) == "vkdut-mps01"


def test_default_uses_the_running_node(monkeypatch):
    monkeypatch.setattr(pytest_plugin, "list_dut_nodes", lambda: ["vkdut-alphaq"])
    assert resolve_node_name(_Config(host="vk-board-aaef32.local")) == "vkdut-alphaq"


def test_default_fails_the_test_when_ambiguous(monkeypatch):
    monkeypatch.setattr(pytest_plugin, "list_dut_nodes",
                        lambda: ["vkdut-alphaq", "vkdut-betaq"])
    with pytest.raises(pytest.fail.Exception, match="--audiomock-node"):
        resolve_node_name(_Config(host="vk-board-aaef32.local"))
