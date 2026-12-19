from django.urls import path

from apps.core.crud import crud_urls

from . import views

app_name = "finance"
urlpatterns = [
    path("", views.home, name="home"),
    path("reports/trial-balance/", views.trial_balance, name="trial_balance"),
    path("reports/ledger/", views.ledger, name="ledger"),
    path("reports/ledger/<int:pk>/", views.ledger, name="ledger_for"),
    path("reports/income/", views.income, name="income"),
    path("reports/balance-sheet/", views.balance_sheet, name="balance_sheet"),
    path("reports/vat/", views.vat, name="vat"),
    path("journal/<int:pk>/post/", views.journal_post, name="journal_post"),
    path("journal/<int:pk>/reverse/", views.journal_reverse, name="journal_reverse"),
    path("voucher/<int:pk>/post/", views.voucher_post, name="voucher_post"),
    path("voucher/<int:pk>/entry/", views.voucher_entry, name="voucher_entry"),
    path("period/<int:pk>/close/", views.period_close, name="period_close"),
    path("period/<int:pk>/reopen/", views.period_reopen, name="period_reopen"),
    *crud_urls(views.AccountCrud, views.CostCenterCrud, views.JournalCrud, views.VoucherCrud, views.PeriodCrud),
]
