"""Learning from the tracker: actually applying to a found position is a strong signal."""

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from loopbaan.models import Application

APPLIED_DELTA = 2


@receiver(pre_save, sender=Application)
def remember_status(sender, instance, **kwargs):
    if instance.pk:
        instance._old_status = Application.objects.filter(pk=instance.pk).values_list("status", flat=True).first()
    else:
        instance._old_status = None


@receiver(post_save, sender=Application)
def learn_from_applying(sender, instance, created, **kwargs):
    if created or instance.status != Application.Status.APPLIED:
        return
    if getattr(instance, "_old_status", None) == Application.Status.APPLIED:
        return
    candidate = getattr(instance, "candidate", None)
    if candidate is not None:
        from .matching import learn

        learn(candidate, APPLIED_DELTA)
