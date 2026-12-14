"""Pytest fixtures for driving audiomock against an emulated DUT.

Registered as a ``pytest11`` entry point, so installing the package makes these
available everywhere.

``dut_audio`` is the one most tests want: a device pair created for the DUT,
exclusively linked to its PipeWire node, and torn down afterwards.

The DUT's node name comes from the ``--audiomock-node`` option. Without it the
plugin lists the running PipeWire nodes whose names start with the node prefix
(``--audiomock-node-prefix`` or the ``audiomock_node_prefix`` ini value,
``dut-`` by default) and uses the one derived from ``--host``
(``board-0001.local`` -> ``dut-board-0001``) if it exists, otherwise the only
such node running. With several candidates and no match it fails and lists
them; pass ``--audiomock-node`` to pick one.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Iterable, Iterator, List, Optional

import pytest

from .client import AudioMock, AudioMockError, DaemonUnavailable
from .protocol import default_socket_path

DEFAULT_NODE_PREFIX = "dut-"


def pytest_addoption(parser):
    group = parser.getgroup("audiomock")
    group.addoption(
        "--audiomock-socket",
        action="store",
        default=None,
        help="Path to the audiomockd control socket "
             "(default: $XDG_RUNTIME_DIR/audiomockd.sock)",
    )
    group.addoption(
        "--audiomock-node",
        action="store",
        default=None,
        help="PipeWire node name of the DUT, e.g. dut-vm01. Defaults to the "
             "prefixed node derived from --host if it is running, else the only "
             "running prefixed node. Must be specific: the pattern is a substring "
             "match, so 'qemu' matches every running emulator.",
    )
    group.addoption(
        "--audiomock-node-prefix",
        action="store",
        default=None,
        help="Prefix of the DUT PipeWire node names to look for when "
             "--audiomock-node is not given (default: the audiomock_node_prefix "
             "ini value, else 'dut-').",
    )
    parser.addini(
        "audiomock_node_prefix",
        "Prefix of the DUT PipeWire node names (default 'dut-').",
        default=DEFAULT_NODE_PREFIX,
    )


@pytest.fixture(scope="session")
def audiomock_socket(request) -> Path:
    configured = request.config.getoption("--audiomock-socket")
    return Path(configured) if configured else default_socket_path()


@pytest.fixture(scope="session")
def audiomock_daemon(audiomock_socket) -> AudioMock:
    """A reachable audiomockd.

    Fails rather than skips. A test that asks for this fixture has declared it
    needs injected or captured audio; if the daemon is gone that test is not
    "inapplicable here", it is unverified. Skipping made a dead daemon look like
    a clean run: audiomockd exited mid-session once and twenty line-in tests
    skipped while the suite still reported green, which is exactly the silent
    coverage loss these tests exist to prevent.

    Selection is the job of the ``requires_audiomock`` marker and the capability
    gates, not of this fixture. Deselect on a target that cannot run audiomock;
    do not let an absent daemon quietly excuse the tests.
    """
    client = AudioMock(audiomock_socket)
    try:
        status = client.status()
    except DaemonUnavailable as exc:
        pytest.fail(
            f"{exc}\n"
            f"These tests require audiomock; a missing daemon is a broken rig, "
            f"not a reason to pass. Start it with `audiomockd` (or "
            f"`systemctl --user start audiomockd` where the unit is installed), "
            f"or deselect the audiomock tests with -m 'not requires_audiomock'."
        )
    except AudioMockError as exc:
        pytest.fail(f"audiomockd is reachable but unhealthy: {exc}")

    if not status.version:
        pytest.fail("audiomockd returned a status with no version")
    return client


def node_prefix(config) -> str:
    """``--audiomock-node-prefix``, else the ``audiomock_node_prefix`` ini value."""
    return (config.getoption("--audiomock-node-prefix", default=None)
            or config.getini("audiomock_node_prefix") or DEFAULT_NODE_PREFIX)


def host_node_name(host: str, prefix: str = DEFAULT_NODE_PREFIX) -> str:
    """``board-0001.local`` -> ``dut-board-0001``."""
    nickname = str(host).split(".")[0]
    return nickname if nickname.startswith(prefix) else f"{prefix}{nickname}"


def list_dut_nodes(prefix: str = DEFAULT_NODE_PREFIX) -> List[str]:
    """Names of the running ``<prefix>*`` PipeWire nodes, from their ports.

    Uses ``pw-link``, the same port listing the daemon matches link patterns
    against. Raises ``RuntimeError`` when PipeWire cannot be queried.
    """
    nodes = set()
    for flag in ("-o", "-i"):
        try:
            out = subprocess.run(["pw-link", flag], capture_output=True, text=True,
                                 timeout=10)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"cannot list PipeWire ports with pw-link: {exc}") from exc
        if out.returncode != 0:
            raise RuntimeError(
                f"pw-link {flag} failed ({out.returncode}): {out.stderr.strip()}"
            )
        for line in out.stdout.splitlines():
            node = line.strip().split(":", 1)[0]
            if node.startswith(prefix):
                nodes.add(node)
    return sorted(nodes)


def select_dut_node(host: Optional[str], nodes: Iterable[str],
                    prefix: str = DEFAULT_NODE_PREFIX) -> str:
    """Pick the DUT node from the running ``<prefix>*`` nodes.

    The node derived from ``host`` wins when it is running; otherwise a single
    running node is unambiguous. Anything else raises ``LookupError`` with a
    message naming the candidates.
    """
    nodes = sorted(set(nodes))
    derived = host_node_name(host, prefix) if host else None
    if derived and derived in nodes:
        return derived
    if len(nodes) == 1:
        return nodes[0]
    if not nodes:
        raise LookupError(
            f"no {prefix}* PipeWire node is running"
            + (f" (looked for {derived} from --host)" if derived else "")
            + ". Is the DUT running with audio enabled? Pass --audiomock-node "
            "to name its node explicitly."
        )
    raise LookupError(
        f"several {prefix}* PipeWire nodes are running ({', '.join(nodes)})"
        + (f" and none is {derived} (derived from --host)" if derived else "")
        + ". Pass --audiomock-node to pick the DUT."
    )


def resolve_node_name(config) -> str:
    """``--audiomock-node`` if given, else :func:`select_dut_node` over the
    running nodes. Fails the test with the reason when neither works."""
    explicit = config.getoption("--audiomock-node")
    if explicit:
        return explicit

    host = config.getoption("--host", default=None)
    try:
        prefix = node_prefix(config)
        return select_dut_node(host, list_dut_nodes(prefix), prefix)
    except (LookupError, RuntimeError) as exc:
        pytest.fail(f"cannot infer the DUT's PipeWire node: {exc}")


@pytest.fixture(scope="session")
def audiomock_node_name(request) -> str:
    """PipeWire node name of the DUT under test."""
    return resolve_node_name(request.config)


def _assert_no_physical_audio(node_name: str) -> None:
    """Fail if the DUT is wired to real hardware.

    Linking non-exclusively is only safe when the emulator is pointed at private
    null endpoints (its own null sink and virtual source). Started without
    them, the DUT lands on the host's default sink and source instead:
    the developer's microphone feeds the device under test, so room noise sits
    inside every input-level and silence assertion, and the device plays out of
    their speakers. That is a wrong answer, not a flaky one, so refuse rather
    than measure it.
    """
    try:
        out = subprocess.run(["pw-link", "-l"], capture_output=True, text=True,
                             timeout=10)
    except (OSError, subprocess.SubprocessError):
        return  # no pw-link: nothing to check against, carry on
    if out.returncode != 0:
        return

    physical, seen_dut = [], False
    for line in out.stdout.splitlines():
        stripped = line.strip()
        if not line.startswith((" ", "\t")):
            seen_dut = stripped.startswith(f"{node_name}:")
            continue
        peer = stripped.lstrip("|<->").strip()
        if seen_dut and peer.startswith("alsa_"):
            physical.append(peer)

    if physical:
        pytest.fail(
            f"{node_name} is linked to physical audio hardware "
            f"({', '.join(sorted(set(physical)))}). The DUT must run on its own "
            f"null endpoints: restart it with its own null sink and "
            f"virtual source as QEMU's audio targets. Measuring through the host's speakers and "
            f"microphone would mix room noise into every capture."
        )


@pytest.fixture(scope="session")
def dut_audio(request, audiomock_daemon, audiomock_node_name) -> Iterator[AudioMock]:
    """A device pair linked alongside the DUT's private null endpoints.

    Creates a pair named after the DUT node so concurrent DUTs do not collide,
    links it, and unlinks and destroys it afterwards.

    The link is deliberately **not** exclusive. It used to be, to stop
    WirePlumber routing the DUT to real speakers and a real microphone; that
    job belongs to whatever starts the emulator: give each one its own null
    sink and virtual source and name them as QEMU's targets, so no physical
    device is ever in the path.

    Exclusivity actively broke things once that was in place. It tore down the
    null-endpoint links, and `unlink()` at session teardown left the emulator's
    output stream connected to nothing at all. QEMU drives AC97 DMA from its
    backend's process callback, so an unconsumed output stream stops the DMA:
    the guest's `hw_ptr` never leaves 0, writes fail with EIO, and every later
    capture is well-formed digital silence at -96 dBFS. The DUT stayed that way
    until it was restarted, so one session poisoned the next.

    Fails rather than skips when the link cannot be made: a linked-looking but
    unlinked pair still produces valid all-zero recordings, and a test that
    "passes" on silence is worse than one that errors.
    """
    prefix = node_prefix(request.config)
    device = audiomock_node_name[len(prefix):] if audiomock_node_name.startswith(prefix) \
        else audiomock_node_name
    device = device or "dut"
    client = AudioMock(audiomock_daemon.socket_path, device=device)

    existing = {d.name for d in audiomock_daemon.devices()}
    created_here = device not in existing
    if created_here:
        client.create_device(
            device,
            source_description=f"Virtual Mic ({device})",
            sink_description=f"Virtual Speaker ({device})",
        )

    try:
        # Drop our own stale links first. `link()` reports how many it
        # *created*, and connect() is a no-op on a link that already exists, so
        # a pair left behind by an earlier session reports created=0 and
        # require=True raises even though the DUT is correctly wired.
        # Exclusive mode never hit this because it cleared our side first; this
        # keeps that half without also tearing down the DUT's null endpoints.
        try:
            client.unlink()
        except AudioMockError:
            pass
        client.link(node_pattern=audiomock_node_name, exclusive=False, require=True)
        _assert_no_physical_audio(audiomock_node_name)

        # A job still running here was leaked by an earlier run or another
        # session, and would feed this DUT for the whole session: every
        # silence assertion would be meaningless and every capture polluted.
        # Clear it at the door rather than letting each test discover it.
        stale = next(
            (d for d in client.devices() if d.name == device and d.busy), None
        )
        if stale is not None:
            kind = stale.active_job.kind if stale.active_job else "unknown"
            logging.getLogger(__name__).warning(
                "audiomock device %r had a leaked %s job at session start; "
                "stopping it before any test runs", device, kind,
            )
            client.stop()

        yield client
    finally:
        try:
            client.stop()
        except AudioMockError:
            pass
        try:
            client.unlink()
        except AudioMockError:
            pass
        if created_here:
            try:
                client.destroy_device(device)
            except AudioMockError:
                pass


@pytest.fixture
def dut_audio_capture(dut_audio, tmp_path):
    """Factory for a capture of the DUT's audio output.

    ``factory(seconds=6, name="page.wav") -> contextmanager`` yielding a
    :class:`~audiomock.results.Capture`. Files land under ``tmp_path`` unless an
    absolute path is given.
    """
    def factory(seconds: float = 5.0, name: str = "capture.wav", **kwargs):
        target = Path(name)
        if not target.is_absolute():
            target = tmp_path / target
        return dut_audio.capture(target, seconds=seconds, **kwargs)

    return factory
