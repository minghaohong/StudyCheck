from django.core.management.base import BaseCommand, CommandError

from dashboard.models import WeChatExecutor
from dashboard.wechat_delivery import new_executor_token, token_hash


class Command(BaseCommand):
    help = "Create or rotate a least-privilege WeChat executor credential."

    def add_arguments(self, parser):
        parser.add_argument("name")
        parser.add_argument("--channel", action="append", dest="channels", required=True)

    def handle(self, *args, **options):
        name = str(options["name"] or "").strip()
        channels = list(dict.fromkeys(str(item).strip() for item in options["channels"] if str(item).strip()))
        if not name or not channels:
            raise CommandError("name and at least one --channel are required")
        raw = new_executor_token()
        executor, created = WeChatExecutor.objects.update_or_create(
            name=name,
            defaults={
                "token_hash": token_hash(raw),
                "allowed_channel_ids": channels,
                "is_active": True,
            },
        )
        action = "created" if created else "rotated"
        self.stdout.write(self.style.SUCCESS(f"executor {action}: {executor.name}"))
        self.stdout.write("TOKEN (shown once): " + raw)
        self.stdout.write("CHANNELS: " + ", ".join(channels))
