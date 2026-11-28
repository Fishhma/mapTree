from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete, pre_delete
from django.dispatch import receiver

from .models import Family, Person, SourceFile


def drop_hollow_families(family_ids=None) -> int:
    """Убрать «пустые» семьи: без детей и меньше чем с двумя партнёрами.

    Такая семья ничего не значит (брак — это двое, а одинокий родитель — это дети),
    зато в древе от неё торчит отросток линии брака. family_ids — проверить только эти
    семьи (None — все, так делает миграция 0004). Возвращает, сколько удалено.
    """
    hollow = Family.objects.filter(children=None).filter(Q(partner1=None) | Q(partner2=None))
    if family_ids is not None:
        hollow = hollow.filter(pk__in=family_ids)
    return hollow.delete()[1].get("genealogy.Family", 0)


@receiver(pre_delete, sender=Person)
def remember_families(sender, instance, **kwargs):
    """Перед удалением запомнить семьи человека: только они могут опустеть."""
    ids = set(Family.objects.filter(Q(partner1=instance) | Q(partner2=instance)).values_list("pk", flat=True))
    if instance.parent_family_id:
        ids.add(instance.parent_family_id)
    instance._families_to_check = ids


@receiver(post_delete, sender=Person)
def drop_empty_families(sender, instance, **kwargs):
    """После удаления человека убираем его семьи, от которых остался один партнёр без детей.

    Только семьи удалённого человека: чужие древа и другие семьи этого древа (например,
    брак из GEDCOM, где супруг неизвестен, но есть дата) не трогаются.
    """
    ids = getattr(instance, "_families_to_check", None)
    if ids:
        drop_hollow_families(ids)


@receiver(post_delete, sender=SourceFile)
def delete_file_from_disk(sender, instance, **kwargs):
    """Файл материала (скан, фото) и его уменьшенные копии удаляются с диска вместе с записью о нём.

    Только после успешного завершения транзакции: если удаление откатится, файл останется.
    """
    for field in (instance.file, instance.thumbnail, instance.view_copy):   # оригинал и его копии
        if field:
            name, storage = field.name, field.storage
            transaction.on_commit(lambda name=name, storage=storage: storage.delete(name))
