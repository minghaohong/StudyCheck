import time

from django.core.management.base import BaseCommand

from collab_console.services.task_runner import RunnerBusy, run_once
from collab_console.services.state_sync import sync_mechanism_records


class Command(BaseCommand):
    help = "执行一个排队中的受限 E 测试任务"

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="持续轮询任务队列")
        parser.add_argument("--interval", type=int, default=10, help="空队列轮询秒数（5-300）")
        parser.add_argument(
            "--idle-log-interval",
            type=int,
            default=300,
            help="空闲状态日志最短间隔秒数（60-3600）；任务和错误仍立即输出",
        )

    def handle(self, *args, **options):
        interval = max(5, min(int(options["interval"]), 300))
        if options["loop"]:
            idle_log_interval = max(60, min(int(options["idle_log_interval"]), 3600))
            self.stdout.write(
                f"RUNNER_LOOP interval={interval}s idle_log_interval={idle_log_interval}s"
            )
            last_idle_log_at: float | None = None
            while True:
                now = time.monotonic()
                emit_idle = last_idle_log_at is None or now - last_idle_log_at >= idle_log_interval
                outcome = self._run_one(emit_idle=emit_idle)
                if outcome == "idle" and emit_idle:
                    last_idle_log_at = now
                elif outcome != "idle":
                    # 状态变化后，下一次进入空闲时记录一次，便于运维判断任务已处理完。
                    last_idle_log_at = None
                time.sleep(interval)
        else:
            self._run_one()

    def _run_one(self, *, emit_idle: bool = True) -> str:
        synced = sync_mechanism_records()
        try:
            task = run_once()
        except RunnerBusy as exc:
            self.stdout.write(f"BUSY {exc}")
            return "busy"
        if task is None:
            if emit_idle:
                self.stdout.write(f"NO_QUEUED_TASK synced={synced}")
            return "idle"
        else:
            self.stdout.write(f"{task.status.upper()} {task.task_id}")
            return "task"
