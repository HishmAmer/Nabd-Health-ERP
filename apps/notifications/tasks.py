from celery import shared_task

from .models import Message
from .services import MAX_ATTEMPTS, deliver


@shared_task(bind=True, max_retries=MAX_ATTEMPTS - 1, default_retry_delay=60)
def send_message_task(self, message_id):
    msg = Message.objects.filter(pk=message_id).first()
    if msg is None:
        return
    deliver(msg)
    if msg.status == "failed" and msg.attempts < MAX_ATTEMPTS and not self.request.is_eager:
        raise self.retry(countdown=60 * msg.attempts)


@shared_task
def retry_failed():
    for msg in Message.objects.filter(status__in=["failed", "queued"], attempts__lt=MAX_ATTEMPTS)[:200]:
        deliver(msg)
