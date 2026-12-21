"""Seeded lock-lifecycle hunt over two to four real coordinators.
Each client is a real SqlCollaborationCoordinator with its own session, user
and computer over one shared fake database (two_session_model.py). A seed
picks how many clients run (a different-user pair, the same user on a second
computer, a read-only account) and a sequence of presentation-level actions:
selections that hold a lease, moves and undos under it, an Edit Condition
dialog that leases every Condition and saves through its lease, deletes,
creates, reloads, faults, sleep past the lease, and close/reopen.
After every action the lock invariants are checked; at the end every client
deselects and closes its dialogs and the model's convergence, residue and
terminal-status invariants run. Nothing here touches SQL Server, settings or
files.
"""

from __future__ import annotations

import re

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
)
from ost_visualizer.application.dtos.local_draft_dtos import LocalDraftState
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.shared import texts as shared_texts
from tests.helpers.sql.two_session_model import (
    _PERFORMERS,
    TwoSessionModel,
    convergence_violations,
    describe,
    entity,
    let_placer_grace_end,
    residue_violations,
    terminal_violations,
)

# (name, user, computer, read-only): the same Windows user on two computers,
# a different user, and a read-only account.
CLIENTS = (
    ("A", "alice", "PC-1", False),
    ("B", "bob", "PC-2", False),
    ("C", "alice", "PC-3", False),
    ("D", "reader", "PC-4", True),
)
LOCK_OPERATIONS = (
    ("select", 8),
    ("select_pair", 2),
    ("deselect", 5),
    ("move_selected", 7),
    ("undo_selected", 3),
    ("edit_takeoff", 2),
    ("open_condition_dialog", 3),
    ("save_condition_dialog", 3),
    ("close_condition_dialog", 3),
    ("delete_takeoffs", 1),
    ("create_takeoff", 2),
    ("rename_condition", 1),
    ("reload", 1),
    ("fault_lost_reply", 1),
    ("fault_fail_after_lock", 1),
    ("fault_projection", 1),
    ("sleep", 1),
    ("close_reopen", 1),
    ("wait", 4),
)
_NAMES = tuple(name for name, _weight in LOCK_OPERATIONS)
_WEIGHTS = tuple(weight for _name, weight in LOCK_OPERATIONS)
_DIALOG = "edit-condition"
_PAIR = 2
_OWNER_SENTENCE = re.compile(r"This item is being edited by \S+ on \S+\.")
_PLAIN_TEXTS = frozenset(
    value
    for name, value in vars(shared_texts).items()
    if name.isupper() and isinstance(value, str)
)


def client_count(seed: int) -> int:
    return 2 + seed % 3


def lock_sequence(seed: int, length: int = 30) -> list[tuple]:
    """A reproducible list of (client index, operation, choice, interleave)."""
    rng = NonCryptographicRandom(seed)
    clients = client_count(seed)
    return [
        (
            rng.randrange(clients),
            rng.choices(_NAMES, _WEIGHTS)[0],
            rng.randrange(1_000_000),
            rng.randrange(4),
        )
        for _ in range(length)
    ]


def _pick(items, choice):
    return items[choice % len(items)] if items else None


def _dependencies(client, uid):
    row = client.reconciliation.local.get(("takeoff", uid)) or {}
    return tuple(
        entity(kind, str(row[field]))
        for kind, field in (("condition", "condition"), ("page", "page"))
        if row.get(field)
    )


def _select(model, client, choice):
    uid = _pick(client.local_uids("takeoff"), choice)
    if uid is not None and ("takeoff", uid) not in client.leases:
        client.select(entity("takeoff", uid), _dependencies(client, uid))


def _select_pair(model, client, choice):
    takeoffs = [
        uid
        for uid in client.local_uids("takeoff")
        if ("takeoff", uid) not in client.leases
    ]
    if len(takeoffs) >= _PAIR:
        first = takeoffs[choice % len(takeoffs)]
        second = takeoffs[(choice + 1) % len(takeoffs)]
        client.select_many(
            (entity("takeoff", first), entity("takeoff", second)),
            _dependencies(client, first) + _dependencies(client, second),
        )


def _move(model, client, choice, *, use_lease: bool):
    identity = _pick(sorted(client.leases), choice)
    if identity is None:
        return
    handle = client.leases[identity]
    client.submit(
        "move takeoff" if use_lease else "undo move",
        handle.resources,
        [
            ("update", resource.lease_identity, {"x": choice % 100}, None)
            for resource in handle.resources
        ],
        mutation_type=CollaborationMutationType.PLAN_GEOMETRY,
        use_lease=handle if use_lease else None,
    )


def _open_dialog(model, client, choice):
    conditions = client.local_uids("condition")
    if _DIALOG not in client.dialogs and conditions:
        client.open_dialog(_DIALOG, [entity("condition", uid) for uid in conditions])


def _save_dialog(model, client, choice):
    handle = client.dialogs.get(_DIALOG)
    if handle is None:
        return
    condition = _pick(handle.resources, choice)
    client.submit(
        "save condition",
        (condition,),
        [("update", condition.lease_identity, {"name": f"C-{choice % 50}"}, None)],
        use_lease=handle,
    )


def _close_dialog(model, client, choice):
    client.close_dialog(_DIALOG)


_LOCK_PERFORMERS = {
    "select": _select,
    "select_pair": _select_pair,
    "move_selected": lambda m, c, choice: _move(m, c, choice, use_lease=True),
    "undo_selected": lambda m, c, choice: _move(m, c, choice, use_lease=False),
    "open_condition_dialog": _open_dialog,
    "save_condition_dialog": _save_dialog,
    "close_condition_dialog": _close_dialog,
}


def perform_lock_action(model, client, name: str, choice: int) -> None:
    performer = _LOCK_PERFORMERS.get(name)
    if performer is not None:
        performer(model, client, choice)
        return
    _PERFORMERS[name](model, client, name, choice, client.local_uids("takeoff"))


def _held_handles(client):
    handles = {id(handle): handle for handle in client.leases.values()}
    handles.update({id(handle): handle for handle in client.dialogs.values()})
    for handle in handles.values():
        draft = client.drafts.get(handle.draft_id)
        if draft is not None and draft.state == LocalDraftState.ACTIVE:
            yield handle


def step_violations(model: TwoSessionModel) -> list[str]:
    """Lock invariants that must hold between any two worker steps."""
    found = []
    server = model.database.server
    with model.database.guard:
        live = server._live_locks()
        holders: dict[tuple, list[str]] = {}
        for client in model.clients:
            runtime = client.runtime()
            session = runtime.session if runtime is not None else None
            fresh = session is not None and server._session_is_active(
                session.session_id
            )
            for handle in _held_handles(client):
                for lock in handle.locks:
                    identity = lock.resource.lease_identity
                    if fresh:
                        # A session past its lease (asleep, not yet resumed)
                        # owns nothing: its next write or heartbeat is refused.
                        holders.setdefault(identity, []).append(client.name)
                    row = live.get(identity)
                    if fresh and (
                        row is None
                        or row["token"] != lock.lock_token
                        or row["owner"] != session.session_id
                    ):
                        found.append(
                            f"WRONG-STATE {client.name} holds {identity} "
                            f"without its lock (row {row and row['owner'][:8]})"
                        )
    for client in model.clients:
        if not client.dispatcher._queue.empty():
            continue  # a lease-lost notice may still be on its way to the UI
        held = list(client.leases.items()) + [
            (handle.resources, handle) for handle in client.dialogs.values()
        ]
        for what, handle in held:
            # A conflicted draft still holds its lease; a finished one is gone.
            if client.drafts.get(handle.draft_id) is None:
                found.append(
                    f"WRONG-STATE {client.name} still shows {what} as being "
                    "edited but its lease ended without notice"
                )
    found.extend(
        f"WRONG-STATE {identity} held by {sorted(names)} at once"
        for identity, names in holders.items()
        if len(set(names)) > 1
    )
    return found


def refusal_violations(model: TwoSessionModel) -> list[str]:
    found = [
        f"COSMETIC {client.name} was told {message!r}"
        for client in model.clients
        for message in client.refusals
        if message not in _PLAIN_TEXTS and not _OWNER_SENTENCE.fullmatch(message)
    ]
    found.extend(
        f"WRONG-STATE {client.name} was refused {resources} for an edit "
        "it does not have open"
        for client in model.clients
        for resources in client.unjustified_refusals
    )
    return found


def release_violations(model: TwoSessionModel, running) -> list[str]:
    """Once every edit is closed and every placer's grace has ended, any
    writable session can take any item."""
    let_placer_grace_end(model)
    found = []
    for client in running:
        if client.read_only or client.state() != client.settled_state:
            continue
        before = len(client.refusals)
        for uid in client.local_uids("takeoff"):
            client.select(entity("takeoff", uid))
        _open_dialog(model, client, 0)
        model.settle()
        found.extend(
            f"STUCK {client.name} still refused after every edit closed: {message!r}"
            for message in client.refusals[before:]
        )
        client.deselect_all()
        client.close_dialog(_DIALOG)
        model.settle()
    return found


def run_lock_sequence(sequence, *, clients: int = 2, takeoffs: int = 4):
    """Replay a lock sequence on a fresh model; return (violations, model)."""
    model = TwoSessionModel()
    violations: list[str] = []
    try:
        model.seed_bid(takeoffs)
        running = [
            model.add_client(name, user=user, computer=computer, read_only=read_only)
            for name, user, computer, read_only in CLIENTS[:clients]
        ]
        for client in running:
            model.open(client)
        for index, (client_index, name, choice, interleave) in enumerate(sequence):
            client = running[client_index]
            perform_lock_action(model, client, name, choice)
            for offset in range(interleave):
                target = running[(choice + offset) % len(running)]
                target.step()
                if (choice >> offset) & 1:
                    target.pump()
            found = step_violations(model)
            if found:
                violations.extend(f"step {index} ({name}): {item}" for item in found)
                break
        if not model.settle():
            violations.extend(
                f"STUCK {describe(client)}"
                for client in running
                if not model.quiet(client)
            )
        violations += step_violations(model)
        for client in running:
            client.deselect_all()
            client.close_dialog(_DIALOG)
        model.settle()
        violations += release_violations(model, running)
        violations += convergence_violations(model)
        violations += residue_violations(model)
        violations += refusal_violations(model)
        for client in running:
            violations += terminal_violations(client)
            if client.background_dialogs:
                violations.append(
                    f"{client.name}: background dialogs {client.background_dialogs}"
                )
    finally:
        violations += model.close()
    return violations, model
