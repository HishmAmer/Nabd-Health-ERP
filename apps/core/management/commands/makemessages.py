from django.core.management.commands import makemessages


class Command(makemessages.Command):
    # Views import gettext_lazy as _l next to gettext as _; xgettext must know the alias.
    xgettext_options = [*makemessages.Command.xgettext_options, "--keyword=_l"]
