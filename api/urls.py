"""The v1 API.

Routes are nested the way a CA firm thinks. Not "list the statements" but "list
*this client's* statements" -- every piece of work happens in the context of one
client, and a URL that does not say which client is a URL that invites a missing
filter.

The exceptions are the by-id routes (``/transactions/{id}/``,
``/classifications/{id}/``, ``/journal-entries/{id}/``). Those exist because a
client holding an id from a list should be able to act on it without
reconstructing the path it came from. They are firm-scoped, never global.
"""

from __future__ import annotations

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from api.views.analysis import (
    BudgetViewSet,
    CostCentreReportViewSet,
    CostCentreTagViewSet,
    CostCentreViewSet,
)
from api.views.assets import AssetViewSet
from api.views.assistant import AssistantPauseView, NextBatchView
from api.views.audit import AuditLogView
from api.views.audit_trail import AuditTrailView
from api.views.banking import (
    BankAccountViewSet,
    StatementUploadView,
    StatementViewSet,
    TransactionViewSet,
)
from api.views.billing import BillViewSet
from api.views.books import BooksView
from api.views.cheques import ChequeViewSet
from api.views.classify import (
    ClassificationViewSet,
    LedgerAccountViewSet,
    PartyViewSet,
    ReviewQueueViewSet,
    RuleViewSet,
)
from api.views.close import CloseView
from api.views.core import ClientProfileView, ClientViewSet, JobViewSet, MeView
from api.views.dashboard import ClientAlertsView, ClientSnapshotView, FirmAlertsView, PortfolioView
from api.views.documents import (
    DocumentDownloadView,
    DocumentPageView,
    DocumentPreviewView,
    DocumentTextView,
    FirmDocumentListView,
)
from api.views.duplicates import DuplicateViewSet
from api.views.gst import (
    GstinCheckView,
    Gstr1FileViewSet,
    Gstr1SourceViewSet,
    Gstr1UploadViewSet,
    PortalConnectViewSet,
    RegistrationViewSet,
    RunSignOffView,
    RunViewSet,
)
from api.views.gst_advances import AdvancesViewSet
from api.views.gst_e_documents import BillEDocumentViewSet, NicViewSet, TripSheetViewSet
from api.views.gst_purchase_year import PurchaseYearViewSet
from api.views.gst_returns import PortalReturnFileViewSet, PortalReturnViewSet
from api.views.gst_sales import SalesReconSignOffView, SalesReconViewSet
from api.views.gst_yearend import MonthlyTaxViewSet, NineCFiledView, NineCViewSet
from api.views.invoices import InvoiceReadingViewSet
from api.views.ledger import (
    ApprovalView,
    JournalEntryViewSet,
    ReconciliationView,
    ReportView,
    StatementSettingsView,
)
from api.views.manufacturing import BomViewSet
from api.views.overview import FirmMetricsView, FirmOverviewView
from api.views.partyreports import OpenItemsView, OutstandingView
from api.views.payment_files import PaymentFileViewSet
from api.views.payroll import EmployeeViewSet, PayrollRunViewSet
from api.views.stock import GodownViewSet, StockEntryViewSet, StockItemViewSet
from api.views.tally import TallyImportViewSet
from api.views.tds import TdsChallanViewSet
from api.views.voucher_series import CustomVoucherTypeViewSet, NumberingView, VoucherClassViewSet
from api.views.workload import MyWorkView, PeopleWorkView, WorkFlowView
from teams.views import FirmOwnerView, FirmSettingsView

app_name = "api"

#: Collections addressed by id, across clients but never across firms.
root = DefaultRouter()
root.register("clients", ClientViewSet, basename="client")
root.register("jobs", JobViewSet, basename="job")
root.register("transactions", TransactionViewSet, basename="transaction")
root.register("classifications", ClassificationViewSet, basename="classification")
root.register("journal-entries", JournalEntryViewSet, basename="journal-entry")
root.register("bank-accounts", ReconciliationView, basename="bank-account-reconciliation")

#: Everything that belongs to one client.
per_client = DefaultRouter()
per_client.register("bank-accounts", BankAccountViewSet, basename="client-bank-account")
per_client.register("statements", StatementViewSet, basename="client-statement")
per_client.register("ledgers", LedgerAccountViewSet, basename="client-ledger")
per_client.register("parties", PartyViewSet, basename="client-party")
per_client.register("duplicates", DuplicateViewSet, basename="client-duplicates")
per_client.register("bills", BillViewSet, basename="client-bill")
per_client.register("invoices", InvoiceReadingViewSet, basename="client-invoice")
per_client.register("tds", TdsChallanViewSet, basename="client-tds")
per_client.register("stock-entries", StockEntryViewSet, basename="client-stock-entries")
per_client.register("stock-items", StockItemViewSet, basename="client-stock-items")
per_client.register("godowns", GodownViewSet, basename="client-godowns")
per_client.register("cost-centres", CostCentreViewSet, basename="client-cost-centres")
per_client.register("cost-centre-tags", CostCentreTagViewSet, basename="client-cost-centre-tags")
per_client.register("budgets", BudgetViewSet, basename="client-budgets")
per_client.register("cheques", ChequeViewSet, basename="client-cheques")
per_client.register("boms", BomViewSet, basename="client-boms")
per_client.register("payment-files", PaymentFileViewSet, basename="client-payment-files")
per_client.register("cost-centre-report", CostCentreReportViewSet, basename="client-cost-centre-report")
per_client.register("employees", EmployeeViewSet, basename="client-employee")
per_client.register("payroll", PayrollRunViewSet, basename="client-payroll")
per_client.register("assets", AssetViewSet, basename="client-asset")
per_client.register("rules", RuleViewSet, basename="client-rule")
per_client.register("voucher-types", CustomVoucherTypeViewSet, basename="client-voucher-type")
per_client.register("voucher-classes", VoucherClassViewSet, basename="client-voucher-class")
per_client.register("review-queue", ReviewQueueViewSet, basename="client-review-queue")

#: Ids are UUIDs everywhere, so a router's detail route is pinned to that shape.
#: Without it ``statements/{pk}/`` matches ``statements/upload/`` -- the literal
#: route below is shadowed by the router, and a POST to it answers 405 from a
#: read-only detail view. Matching on shape is sturdier than relying on the
#: order of ``urlpatterns``, which a later edit could quietly reverse.
UUID_LOOKUP = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"

for _router in (root, per_client):
    for _prefix, _viewset, _basename in _router.registry:
        _viewset.lookup_value_regex = UUID_LOOKUP

urlpatterns = [
    path("me/", MeView.as_view(), name="me"),
    path("documents/", FirmDocumentListView.as_view(), name="documents"),
    path("documents/<uuid:pk>/download/", DocumentDownloadView.as_view(), name="document-download"),
    path("documents/<uuid:pk>/preview/", DocumentPreviewView.as_view(), name="document-preview"),
    path("documents/<uuid:pk>/text/", DocumentTextView.as_view(), name="document-text"),
    path("documents/<uuid:pk>/preview/<int:number>/", DocumentPageView.as_view(), name="document-page"),
    # Literal routes first, so intent beats pattern matching where both would
    # work at all.
    path(
        "clients/<uuid:client_id>/statements/preview/",
        StatementUploadView.as_view({"post": "preview"}),
        name="statement-preview",
    ),
    path(
        "clients/<uuid:client_id>/statements/upload/",
        StatementUploadView.as_view({"post": "create"}),
        name="statement-upload",
    ),
    path(
        "clients/<uuid:client_id>/open-items/",
        OpenItemsView.as_view({"get": "retrieve"}),
        name="open-items",
    ),
    path(
        "clients/<uuid:client_id>/outstanding/",
        OutstandingView.as_view({"get": "retrieve"}),
        name="outstanding",
    ),
    path(
        "clients/<uuid:client_id>/approvals/",
        ApprovalView.as_view({"post": "create"}),
        name="approvals",
    ),
    path(
        "clients/<uuid:client_id>/assistant/next-batch/",
        NextBatchView.as_view(),
        name="assistant-next-batch",
    ),
    path(
        "clients/<uuid:client_id>/assistant/pause/",
        AssistantPauseView.as_view(),
        name="assistant-pause",
    ),
    path(
        "clients/<uuid:client_id>/profile/",
        ClientProfileView.as_view({"get": "retrieve", "patch": "partial_update"}),
        name="client-profile",
    ),
    path("clients/<uuid:client_id>/books/", BooksView.as_view({"get": "retrieve"}), name="books"),
    path(
        "clients/<uuid:client_id>/books/request/",
        BooksView.as_view({"post": "request_approval"}),
        name="books-request",
    ),
    path(
        "clients/<uuid:client_id>/books/return/",
        BooksView.as_view({"post": "return_books"}),
        name="books-return",
    ),
    path(
        "clients/<uuid:client_id>/books/close/",
        CloseView.as_view({"get": "retrieve"}),
        name="books-close",
    ),
    path(
        "clients/<uuid:client_id>/books/close/explain/",
        CloseView.as_view({"post": "explain"}),
        name="books-close-explain",
    ),
    path(
        "clients/<uuid:client_id>/books/close/withdraw/",
        CloseView.as_view({"post": "withdraw"}),
        name="books-close-withdraw",
    ),
    path(
        "clients/<uuid:client_id>/books/approve/",
        BooksView.as_view({"post": "approve"}),
        name="books-approve",
    ),
    path(
        "clients/<uuid:client_id>/books/sign-off/",
        BooksView.as_view({"post": "sign_off"}),
        name="books-sign-off",
    ),
    path(
        "clients/<uuid:client_id>/books/reopen/",
        BooksView.as_view({"post": "reopen"}),
        name="books-reopen",
    ),
    path(
        "clients/<uuid:client_id>/books/mark-reviewed/",
        BooksView.as_view({"post": "mark_reviewed"}),
        name="books-mark-reviewed",
    ),
    path(
        "clients/<uuid:client_id>/reports/trial-balance/",
        ReportView.as_view({"get": "trial_balance"}),
        name="report-trial-balance",
    ),
    path(
        "clients/<uuid:client_id>/reports/client-export/",
        ReportView.as_view({"get": "client_export"}),
        name="report-client-export",
    ),
    path(
        "clients/<uuid:client_id>/reports/financial-statements/export/",
        ReportView.as_view({"get": "financial_statements_export"}),
        name="report-financial-statements-export",
    ),
    path(
        "clients/<uuid:client_id>/reports/financial-statements/settings/",
        StatementSettingsView.as_view({"get": "retrieve", "put": "update"}),
        name="report-financial-statements-settings",
    ),
    path(
        "clients/<uuid:client_id>/reports/financial-statements/",
        ReportView.as_view({"get": "financial_statements"}),
        name="report-financial-statements",
    ),
    path(
        "clients/<uuid:client_id>/reports/profit-and-loss/",
        ReportView.as_view({"get": "profit_and_loss"}),
        name="report-profit-and-loss",
    ),
    path(
        "clients/<uuid:client_id>/reports/inventory/",
        ReportView.as_view({"get": "inventory"}),
        name="report-inventory",
    ),
    path(
        "clients/<uuid:client_id>/reports/stock-reconciliation/",
        ReportView.as_view({"get": "stock_reconciliation"}),
        name="report-stock-reconciliation",
    ),
    path(
        "clients/<uuid:client_id>/reports/stock-reconciliation/use-register/",
        ReportView.as_view({"post": "use_register_stock"}),
        name="report-stock-use-register",
    ),
    path(
        "clients/<uuid:client_id>/reports/gst-tieout/",
        ReportView.as_view({"get": "gst_tieout"}),
        name="report-gst-tieout",
    ),
    path(
        "clients/<uuid:client_id>/reports/gstr3b/",
        ReportView.as_view({"get": "gstr3b", "put": "gstr3b_entries"}),
        name="report-gstr3b",
    ),
    path(
        "clients/<uuid:client_id>/reports/gstr1/file/",
        ReportView.as_view({"get": "gstr1_file"}),
        name="report-gstr1-file",
    ),
    path(
        "clients/<uuid:client_id>/reports/gstr1/place-of-supply/",
        ReportView.as_view({"put": "gstr1_place_of_supply"}),
        name="report-gstr1-place-of-supply",
    ),
    path(
        "clients/<uuid:client_id>/reports/gstr1/supply-types/",
        ReportView.as_view({"get": "gstr1_supply_types", "put": "gstr1_set_supply_types"}),
        name="report-gstr1-supply-types",
    ),
    path(
        "clients/<uuid:client_id>/reports/bills-gstin/",
        ReportView.as_view({"put": "bills_gstin"}),
        name="report-bills-gstin",
    ),
    path(
        "clients/<uuid:client_id>/reports/gstr1/",
        ReportView.as_view({"get": "gstr1"}),
        name="report-gstr1",
    ),
    path(
        "clients/<uuid:client_id>/reports/group-summary/",
        ReportView.as_view({"get": "group_summary"}),
        name="report-group-summary",
    ),
    path(
        "clients/<uuid:client_id>/reports/ledger-monthly/",
        ReportView.as_view({"get": "ledger_monthly"}),
        name="report-ledger-monthly",
    ),
    path(
        "clients/<uuid:client_id>/reports/balance-sheet/",
        ReportView.as_view({"get": "balance_sheet"}),
        name="report-balance-sheet",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/",
        TallyImportViewSet.as_view({"get": "list", "post": "create"}),
        name="tally-imports",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/<uuid:pk>/",
        TallyImportViewSet.as_view({"get": "retrieve"}),
        name="tally-import",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/<uuid:pk>/confirm/",
        TallyImportViewSet.as_view({"post": "confirm"}),
        name="tally-import-confirm",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/discover/",
        TallyImportViewSet.as_view({"post": "discover"}),
        name="tally-import-discover",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/setup/",
        TallyImportViewSet.as_view({"post": "set_up"}),
        name="tally-import-setup",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/bank-report/",
        TallyImportViewSet.as_view({"post": "bank_report"}),
        name="tally-import-bank-report",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/vouchers/",
        TallyImportViewSet.as_view({"post": "vouchers"}),
        name="tally-import-vouchers",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/<uuid:pk>/confirm-vouchers/",
        TallyImportViewSet.as_view({"post": "confirm_vouchers"}),
        name="tally-import-confirm-vouchers",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/<uuid:pk>/undo/",
        TallyImportViewSet.as_view({"post": "undo"}),
        name="tally-import-undo",
    ),
    path("clients/<uuid:client_id>/numbering/", NumberingView.as_view(), name="client-numbering"),
    path("clients/<uuid:client_id>/audit-trail/", AuditTrailView.as_view(), name="client-audit-trail"),
    path(
        "clients/<uuid:client_id>/tally-imports/check-trial-balance/",
        TallyImportViewSet.as_view({"post": "check_trial_balance"}),
        name="tally-import-check-trial-balance",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/post-all/",
        TallyImportViewSet.as_view({"post": "post_all"}),
        name="tally-import-post-all",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/voucher-types/",
        TallyImportViewSet.as_view({"post": "voucher_types"}),
        name="tally-import-voucher-types",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/voucher-runs/",
        TallyImportViewSet.as_view({"get": "voucher_runs"}),
        name="tally-import-voucher-runs",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/<uuid:pk>/voucher-run/",
        TallyImportViewSet.as_view({"get": "voucher_run"}),
        name="tally-import-voucher-run",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/<uuid:pk>/refresh-vouchers/",
        TallyImportViewSet.as_view({"post": "refresh_vouchers"}),
        name="tally-import-refresh-vouchers",
    ),
    path(
        "clients/<uuid:client_id>/tally-imports/<uuid:pk>/discard/",
        TallyImportViewSet.as_view({"post": "discard"}),
        name="tally-import-discard",
    ),
    # GST reconciliation -- a removable add-on: delete this block, api/views/gst.py and gst/.
    path(
        "clients/<uuid:client_id>/gst/gstin-check/",
        GstinCheckView.as_view({"post": "create"}),
        name="gst-gstin-check",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/",
        RegistrationViewSet.as_view({"get": "list", "post": "create"}),
        name="gst-registrations",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/portal/otp/",
        PortalConnectViewSet.as_view({"post": "otp"}),
        name="gst-portal-otp",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/portal/verify/",
        PortalConnectViewSet.as_view({"post": "verify"}),
        name="gst-portal-verify",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/portal/",
        PortalConnectViewSet.as_view({"delete": "destroy"}),
        name="gst-portal-disconnect",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/",
        Gstr1UploadViewSet.as_view({"get": "retrieve"}),
        name="gst-gstr1",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/upload/",
        Gstr1UploadViewSet.as_view({"post": "upload"}),
        name="gst-gstr1-upload",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/source/",
        Gstr1SourceViewSet.as_view({"post": "attach", "delete": "remove"}),
        name="gst-gstr1-source",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/check/",
        Gstr1UploadViewSet.as_view({"post": "check"}),
        name="gst-gstr1-check",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/proceed/",
        Gstr1UploadViewSet.as_view({"post": "proceed"}),
        name="gst-gstr1-proceed",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/nil/",
        Gstr1UploadViewSet.as_view({"post": "nil"}),
        name="gst-gstr1-nil",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/clear/",
        Gstr1FileViewSet.as_view({"post": "clear"}),
        name="gst-gstr1-clear",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/evc/",
        Gstr1FileViewSet.as_view({"post": "evc"}),
        name="gst-gstr1-evc",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr1/<str:month>/file/",
        Gstr1FileViewSet.as_view({"post": "file"}),
        name="gst-gstr1-send",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/advances/",
        AdvancesViewSet.as_view({"get": "list", "post": "create"}),
        name="gst-advances",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/advances/<uuid:advance_id>/",
        AdvancesViewSet.as_view({"delete": "destroy"}),
        name="gst-advance",
    ),
    *(
        path(f"clients/<uuid:client_id>/bills/<uuid:pk>/e-document/{step}", BillEDocumentViewSet.as_view(actions), name=f"bill-e-document-{name}")
        for step, name, actions in (
            ("", "detail", {"get": "retrieve"}), ("irn/", "irn", {"post": "register"}), ("irn/cancel/", "irn-cancel", {"post": "cancel_irn"}),
            ("eway/", "eway", {"post": "make_eway"}), ("eway/cancel/", "eway-cancel", {"post": "cancel_eway"}), ("eway/vehicle/", "eway-vehicle", {"post": "vehicle"}),
            ("eway/transporter/", "eway-transporter", {"post": "transporter"}), ("eway/extend/", "eway-extend", {"post": "extend"}),
            ("refresh/", "refresh", {"post": "refresh"}), ("pdf/", "pdf", {"post": "pdf"}),
        )
    ),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/nic-logins/", NicViewSet.as_view({"get": "list", "post": "create", "delete": "destroy"}), name="gst-nic-logins"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/monthly-tax/<str:month>/", MonthlyTaxViewSet.as_view({"get": "retrieve", "post": "choose"}), name="gst-monthly-tax"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/monthly-tax/<str:month>/fetch/", MonthlyTaxViewSet.as_view({"post": "fetch"}), name="gst-monthly-tax-fetch"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr9c/<str:period>/", NineCViewSet.as_view({"get": "retrieve", "put": "complete"}), name="gst-9c"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr9c/<str:period>/export/", NineCViewSet.as_view({"get": "export"}), name="gst-9c-export"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/gstr9c/<str:period>/filed/", NineCFiledView.as_view({"post": "create"}), name="gst-9c-filed"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/consolidated-eways/", TripSheetViewSet.as_view({"get": "list", "post": "create"}), name="gst-trips"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/consolidated-eways/look-up/", TripSheetViewSet.as_view({"post": "look_up"}), name="gst-trip-look-up"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/consolidated-eways/<uuid:trip_id>/vehicle/", TripSheetViewSet.as_view({"post": "vehicle"}), name="gst-trip-vehicle"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/e-invoicing-applies/", NicViewSet.as_view({"post": "applies"}), name="gst-e-invoicing-applies"),
    path("clients/<uuid:client_id>/gst/registrations/<uuid:pk>/e-invoice/", NicViewSet.as_view({"post": "look_up"}), name="gst-e-invoice"),
    *(
        path(
            f"clients/<uuid:client_id>/gst/registrations/<uuid:pk>/returns/<str:form>/<str:period>/{step}", view.as_view(actions), name=f"gst-return-{name}",
        )
        for step, name, view, actions in (
            ("", "detail", PortalReturnViewSet, {"get": "retrieve", "put": "figures"}),
            ("fetch/", "fetch", PortalReturnViewSet, {"post": "fetch"}),
            ("save/", "save", PortalReturnViewSet, {"post": "save"}),
            ("nil/", "nil", PortalReturnViewSet, {"post": "nil"}),
            ("check/", "check", PortalReturnViewSet, {"post": "check"}),
            ("proceed/", "proceed", PortalReturnViewSet, {"post": "proceed"}),
            ("breakup/", "breakup", PortalReturnViewSet, {"post": "breakup"}),
            ("pay/", "pay", PortalReturnFileViewSet, {"post": "pay"}),
            ("evc/", "evc", PortalReturnFileViewSet, {"post": "evc"}),
            ("file/", "file", PortalReturnFileViewSet, {"post": "file"}),
        )
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/purchase-year/",
        PurchaseYearViewSet.as_view({"get": "year"}),
        name="gst-purchase-year",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/purchase-year/export/",
        PurchaseYearViewSet.as_view({"get": "export"}),
        name="gst-purchase-year-export",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/purchase-year/<str:month>/fetch/",
        PurchaseYearViewSet.as_view({"post": "fetch"}),
        name="gst-purchase-year-fetch",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/",
        SalesReconViewSet.as_view({"get": "year"}),
        name="gst-sales-year",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/export/",
        SalesReconViewSet.as_view({"get": "year_export"}),
        name="gst-sales-year-export",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/<str:month>/",
        SalesReconViewSet.as_view({"get": "retrieve"}),
        name="gst-sales",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/<str:month>/fetch/",
        SalesReconViewSet.as_view({"post": "fetch"}),
        name="gst-sales-fetch",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/<str:month>/gstr1a/",
        SalesReconViewSet.as_view({"get": "gstr1a"}),
        name="gst-sales-gstr1a",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/<str:month>/decisions/",
        SalesReconViewSet.as_view({"post": "decide"}),
        name="gst-sales-decide",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/<str:month>/export/",
        SalesReconViewSet.as_view({"get": "export"}),
        name="gst-sales-export",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/sales-recon/<str:month>/sign-off/",
        SalesReconSignOffView.as_view({"post": "create"}),
        name="gst-sales-sign-off",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/portal-fetch/",
        RunViewSet.as_view({"post": "portal_fetch"}),
        name="gst-run-portal-fetch",
    ),
    path(
        "clients/<uuid:client_id>/gst/registrations/<uuid:pk>/",
        RegistrationViewSet.as_view({"patch": "partial_update", "delete": "destroy"}),
        name="gst-registration",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/",
        RunViewSet.as_view({"get": "list", "post": "create"}),
        name="gst-runs",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/",
        RunViewSet.as_view({"get": "retrieve", "delete": "destroy"}),
        name="gst-run",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/register/",
        RunViewSet.as_view({"post": "register"}),
        name="gst-run-register",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/register-from-books/",
        RunViewSet.as_view({"post": "register_from_books"}),
        name="gst-run-register-from-books",
    ),
    path("clients/<uuid:client_id>/gst/runs/<uuid:pk>/register-rows/", RunViewSet.as_view({"post": "add_row"}), name="gst-run-row-add"),
    path("clients/<uuid:client_id>/gst/runs/<uuid:pk>/register-rows/<uuid:row_id>/", RunViewSet.as_view({"put": "change_row"}), name="gst-run-row"),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/portal/",
        RunViewSet.as_view({"post": "portal"}),
        name="gst-run-portal",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/reconcile/",
        RunViewSet.as_view({"post": "reconcile"}),
        name="gst-run-reconcile",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/decisions/",
        RunViewSet.as_view({"post": "decide"}),
        name="gst-run-decide",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/export/",
        RunViewSet.as_view({"get": "export"}),
        name="gst-run-export",
    ),
    path(
        "clients/<uuid:client_id>/gst/runs/<uuid:pk>/sign-off/",
        RunSignOffView.as_view({"post": "create"}),
        name="gst-run-sign-off",
    ),
    path("team/", include("teams.urls")),
    # Removable: a firm's questions to support (platform_admin/README.md).
    path("support/", include("platform_admin.firm_urls")),
    path("firm/", FirmSettingsView.as_view(), name="firm-settings"),
    path("firm/overview/", FirmOverviewView.as_view(), name="firm-overview"),
    path("firm/portfolio/", PortfolioView.as_view(), name="firm-portfolio"),
    path("firm/alerts/", FirmAlertsView.as_view(), name="firm-alerts"),
    path("clients/<uuid:client_id>/alerts/", ClientAlertsView.as_view(), name="client-alerts"),
    path(
        "clients/<uuid:client_id>/dashboard/", ClientSnapshotView.as_view(), name="client-dashboard"
    ),
    path("firm/metrics/", FirmMetricsView.as_view(), name="firm-metrics"),
    path("firm/work-flow/", WorkFlowView.as_view(), name="firm-work-flow"),
    path("firm/people/", PeopleWorkView.as_view(), name="firm-people"),
    path("me/work/", MyWorkView.as_view(), name="me-work"),
    path("firm/owner/", FirmOwnerView.as_view(), name="firm-owner"),
    path("audit/", AuditLogView.as_view(), name="audit-log"),
    path("", include(root.urls)),
    path("clients/<uuid:client_id>/", include(per_client.urls)),
]
