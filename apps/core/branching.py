def can_see_all_branches(user):
    return bool(user and user.is_authenticated and (user.is_superuser or getattr(user, "all_branches", False)))


def resolve_branch(user, session=None):
    """Branch the user is working in; ``None`` means every branch (only for all-branch users)."""
    from .models import Branch

    if not user or not user.is_authenticated:
        return None
    if can_see_all_branches(user):
        branch_id = (session or {}).get("branch_id")
        if branch_id:
            return Branch.objects.filter(pk=branch_id).first()
        return None
    return user.branch


def allowed_branches(user):
    from .models import Branch

    qs = Branch.objects.filter(is_active=True)
    if can_see_all_branches(user):
        return qs
    return qs.filter(pk=getattr(user, "branch_id", None))


def default_branch(request):
    """Branch to stamp on new records: the working branch, else the user's home branch, else the first one."""
    from .models import Branch

    return (
        getattr(request, "branch", None)
        or getattr(request.user, "branch", None)
        or Branch.objects.filter(is_active=True).first()
    )
