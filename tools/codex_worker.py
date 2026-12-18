"""Run independent, bounded Codex draft tasks before one canonical merge."""

import os
from concurrent.futures import ThreadPoolExecutor
from cycle_worker import CodexWorker, ROLE
from library_cycle import Hold


def ranges(first, last, count):
    size = last - first + 1
    if count < 1 or size < 1:
        raise ValueError("invalid range")
    count = min(size, count)
    return [
        (first + i * size // count, first + (i + 1) * size // count - 1)
        for i in range(count)
    ]


class ScheduledWorker(CodexWorker):
    def __init__(self, cfg, instructions):
        super().__init__(cfg, instructions)
        self.count = min(cfg["options"]["processors"], os.cpu_count() or 1)

    @staticmethod
    def ended(attempt):
        lock = attempt.parent / "child.lock"
        if os.name != "posix" or not lock.is_file():
            return False
        import fcntl

        with lock.open("rb") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True

    def run(self, role, context, folder):
        if os.name != "posix":
            return self.execute(role, context, folder)
        import fcntl

        # A surviving child keeps this open file description locked after controller death.
        with (folder.parent.parent / "child.lock").open("a+b") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.process_fd = handle.fileno()
            try:
                return self.execute(role, context, folder)
            finally:
                self.process_fd = None

    def execute(self, role, context, folder):
        if (
            role == "produce"
            and self.count > 1
            and context["end_page"] > context["next_page"]
        ):
            slices = ranges(context["next_page"], context["end_page"], self.count)

            def draft(pair):
                first, last = pair
                target = folder.parent / f"draft-{first}" / "output"
                target.mkdir(parents=True)
                request = dict(
                    context,
                    assigned_pages=pair,
                    worker_reference=context["worker_reference"] + f"/{first}",
                )
                data = super(ScheduledWorker, self).run("draft", request, target)
                if [row["page"] for row in data["pages"]] != list(
                    range(first, last + 1)
                ):
                    raise Hold("draft pages missing, overlapping or out of order")
                return data

            with ThreadPoolExecutor(len(slices)) as pool:
                context = dict(context, drafts=list(pool.map(draft, slices)))
        return super().run(role, context, folder)
