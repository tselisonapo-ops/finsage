import {BrowserRouter,Navigate,Route,Routes} from "react-router-dom";
import {useEffect,useState} from "react";
import {
  getCompanyId,getToken,opsApi,
  hasPageAccess,firstAccessiblePath,
  updateAccessCache,getAccessCache,
} from "./api/api";

import SecurityGuard from "./components/settings/SecurityGuard";

import SignInPage from "./pages/SignInPage";
import AcceptInvitePage from "./pages/AcceptInvitePage";
import SetupPage from "./pages/SetupPage";

import DashboardPage from "./pages/DashboardPage";
import PeoplePage from "./pages/PeoplePage";
import GovernancePage from "./pages/GovernancePage";
import OrganisationPage from "./pages/OrganisationPage";
import SettingsPage from "./pages/SettingsPage";

import RequestsPage from "./pages/RequestsPage";
import RequestPage from "./pages/RequestPage";
import ApprovalsPage from "./pages/ApprovalsPage";
import BudgetPage from "./pages/BudgetPage";
import QuoteEvaluationPage from "./pages/QuoteEvaluationPage";

import ProcurementPage from "./pages/ProcurementPage";
import ProcurementPoliciesPage from "./pages/ProcurementPoliciesPage";
import ProcurementVendorsPage from "./pages/ProcurementVendorsPage";
import ProcurementSettingsPage from "./pages/ProcurementSettingsPage";
import ProcurementCasePage from "./pages/ProcurementCasePage";
import AwardPage from "./pages/AwardPage";
import PurchaseOrderPage from "./pages/PurchaseOrderPage";
import ReceiptPage from "./pages/ReceiptPage";
import ReturnsPage from "./pages/ReturnsPage";
import ContractsPage from "./pages/ContractsPage";
import ProcurementDashboardPage from "./pages/ProcurementDashboardPage";

import VendorInvoicePage from "./pages/VendorInvoicePage";
import PayablesQueuePage from "./pages/PayablesQueuePage";

import InquiriesPage from "./pages/InquiriesPage";
import InquiryDetailPage from "./pages/InquiryDetailPage";

import FinanceOverviewPage from "./pages/FinanceOverviewPage";
import FinanceMyWorkPage from "./pages/FinanceMyWorkPage";
import PaymentVoucherPage from "./pages/PaymentVoucherPage";
import PaymentVouchersPage from "./pages/PaymentVouchersPage";

import AIAuditDashboard from "./pages/AIAuditDashboard";
import CompanyEmailSettingsPage from "./pages/CompanyEmailSettingsPage";

import InventoryDashboardPage from "./pages/InventoryDashboardPage";
import StockMovementsPage from "./pages/StockMovementsPage";
import StocktakePage from "./pages/StocktakePage";
import WarehousePage from "./pages/WarehousePage";
import WarehousesPage from "./pages/Warehouses";

import HRDashboardPage from "./pages/HRDashboardPage";
import HRDirectoryPage from "./pages/HRDirectoryPage";
import HRLeaveRequestsPage from "./pages/HRLeaveRequestsPage";
import HRAttendancePage from "./pages/HRAttendancePage";
import HRSelfServicePage from "./pages/HRSelfServicePage";
import HRSelfServiceLeavePage from "./pages/HRSelfServiceLeavePage";
import HRPayrollRunsPage from "./pages/HRPayrollRunsPage";

function Protected({children}){
  if(!getToken()||!getCompanyId()) return <Navigate to="/signin" replace/>;
  return children;
}

// ============================================================
// PERMISSION ROUTE GATE
//
// Every restricted page is wrapped in <PageRoute page="...">. The
// backend resolves, per session, which pages the member may open
// (`session.nav`, mirrored into a local access cache); a member who
// types a URL they have no permission for is quietly redirected to
// the first page they CAN open. Pages they do have permission for
// render normally — nothing hidden is reachable, nothing reachable
// is hidden. The backend permission guards keep enforcing anyway.
//
// Self-service members keep access to their Requests pages and HR >
// My Self-Service via plain <Protected> routes.
// ============================================================

function PageRoute({page,children}){
  const companyId=getCompanyId();
  const [access,setAccess]=useState(getAccessCache());

  useEffect(()=>{
    let alive=true;
    opsApi.session(companyId)
      .then(ctx=>{
        if(!alive||!ctx) return;
        setAccess(updateAccessCache(ctx));
      })
      .catch(()=>{});
    return ()=>{alive=false;};
  },[companyId]);

  if(!getToken()||!getCompanyId()) return <Navigate to="/signin" replace/>;

  const source=access||getAccessCache();

  if(source && !hasPageAccess(source,page)){
    return <Navigate to={firstAccessiblePath(source)} replace/>;
  }

  return children;
}

export default function App(){
  const basename=import.meta.env.PROD?"/ops":"/";

  return(
    <BrowserRouter basename={basename}>
      <Routes>
        <Route path="/signin" element={<SignInPage/>}/>
        <Route path="/accept-invite" element={<AcceptInvitePage/>}/>
        <Route path="/ops/accept-invite" element={<AcceptInvitePage/>}/>

        {/* Overview — full-access members */}
        <Route path="/" element={<PageRoute page="dashboard"><DashboardPage/></PageRoute>}/>

        <Route path="/setup" element={<PageRoute page="setup"><SetupPage/></PageRoute>}/>

        <Route path="/people" element={<PageRoute page="people"><PeoplePage/></PageRoute>}/>
        <Route path="/organisation" element={<PageRoute page="organisation"><OrganisationPage/></PageRoute>}/>
        <Route path="/governance" element={<PageRoute page="governance"><GovernancePage/></PageRoute>}/>

        {/* ── REQUESTS — every Nexus member (self-service included) ── */}
        <Route path="/requests" element={<Protected><RequestsPage/></Protected>}/>
        <Route path="/requests/new" element={<Protected><RequestPage/></Protected>}/>
        <Route path="/requests/:requestId" element={<Protected><RequestPage/></Protected>}/>

        <Route path="/approvals" element={<PageRoute page="approvals"><ApprovalsPage/></PageRoute>}/>
        <Route path="/budget" element={<PageRoute page="budget"><BudgetPage/></PageRoute>}/>

        <Route path="/procurement" element={<PageRoute page="procurement"><ProcurementPage/></PageRoute>}/>
        <Route path="/procurement/policies" element={<PageRoute page="procurement"><ProcurementPoliciesPage/></PageRoute>}/>
        <Route path="/procurement/vendors" element={<PageRoute page="procurement"><ProcurementVendorsPage/></PageRoute>}/>
        <Route path="/procurement/settings" element={<PageRoute page="procurement"><ProcurementSettingsPage/></PageRoute>}/>
        <Route path="/procurement/:caseId/evaluation" element={<PageRoute page="procurement"><QuoteEvaluationPage/></PageRoute>}/>
        <Route path="/procurement/:caseId/award" element={<PageRoute page="procurement"><AwardPage/></PageRoute>}/>
        <Route path="/procurement/:caseId/purchase-order/:poId" element={<PageRoute page="procurement"><PurchaseOrderPage/></PageRoute>}/>
        <Route path="/procurement/:caseId/receipts/:receiptId" element={<PageRoute page="procurement"><ReceiptPage/></PageRoute>}/>

        {/* Phase 5 - Returns, Contracts, Dashboard */}
        <Route path="/procurement/receipts/:receiptId/returns" element={<PageRoute page="procurement"><ReturnsPage/></PageRoute>}/>
        <Route path="/procurement/receipts/:receiptId/returns/:returnId" element={<PageRoute page="procurement"><ReturnsPage/></PageRoute>}/>
        <Route path="/procurement/contracts" element={<PageRoute page="procurement"><ContractsPage/></PageRoute>}/>
        <Route path="/procurement/contracts/:contractId" element={<PageRoute page="procurement"><ContractsPage/></PageRoute>}/>
        <Route path="/procurement/dashboard" element={<PageRoute page="procurement"><ProcurementDashboardPage/></PageRoute>}/>

        <Route path="/accounts-payable/invoices/:invoiceId" element={<PageRoute page="finance_payables"><VendorInvoicePage/></PageRoute>}/>

        {/* ── Phase 7 Stage 2: Inquiries ── */}
        <Route path="/inquiries" element={<PageRoute page="inquiries"><InquiriesPage/></PageRoute>}/>
        <Route path="/inquiries/:inquiryId" element={<PageRoute page="inquiries"><InquiryDetailPage/></PageRoute>}/>

        <Route path="/finance" element={<PageRoute page="finance"><FinanceOverviewPage/></PageRoute>}/>
        <Route path="/finance/my-work" element={<PageRoute page="finance_my_work"><FinanceMyWorkPage/></PageRoute>}/>
        <Route path="/finance/payables/invoices" element={<PageRoute page="finance_payables"><PayablesQueuePage queue="inbox"/></PageRoute>}/>
        <Route path="/finance/payables/matching" element={<PageRoute page="finance_payables"><PayablesQueuePage queue="matching"/></PageRoute>}/>
        <Route path="/finance/payables/exceptions" element={<PageRoute page="finance_payables"><PayablesQueuePage queue="exceptions"/></PageRoute>}/>
        <Route path="/finance/payables/ready" element={<PageRoute page="finance_payables"><PayablesQueuePage queue="ready"/></PageRoute>}/>
        <Route path="/finance/payables/invoices/:invoiceId" element={<PageRoute page="finance_payables"><VendorInvoicePage/></PageRoute>}/>
        <Route path="/finance/payables/invoices/:invoiceId/payment-voucher" element={<PageRoute page="finance_payment_vouchers"><PaymentVoucherPage/></PageRoute>}/>
        <Route path="/finance/payables/payment-vouchers" element={<PageRoute page="finance_payment_vouchers"><PaymentVouchersPage/></PageRoute>}/>

        <Route path="/settings/company" element={<PageRoute page="settings"><SettingsPage section="company"/></PageRoute>}/>
        <Route path="/settings/email" element={<PageRoute page="settings"><SettingsPage section="email"/></PageRoute>}/>
        <Route path="/settings/users" element={<PageRoute page="people"><SettingsPage section="users"/></PageRoute>}/>
        <Route path="/settings" element={<PageRoute page="settings"><SettingsPage/></PageRoute>}/>
        <Route path="/procurement/:caseId" element={<PageRoute page="procurement"><ProcurementCasePage/></PageRoute>}/>
        <Route path="/sourcing/:eventId" element={<PageRoute page="procurement"><ProcurementCasePage/></PageRoute>}/>

        {/* ============================================================
         * PHASE 6: INVENTORY & WAREHOUSE MANAGEMENT ROUTES
         * ============================================================ */}

        {/* Warehouse / Inventory Main Shell - Inventory Dashboard */}
        <Route path="/inventory" element={<PageRoute page="inventory"><WarehousePage/></PageRoute>}/>

        {/* Warehouses (sites, zones, storage locations) */}
        <Route path="/inventory/warehouses" element={<PageRoute page="warehouses"><WarehousesPage/></PageRoute>}/>

        {/* Stock Movements (Transaction Journal) */}
        <Route path="/inventory/movements" element={<PageRoute page="stock_movements"><StockMovementsPage companyId={getCompanyId()}/></PageRoute>}/>
        <Route path="/inventory/movements/new" element={<PageRoute page="stock_movements"><StockMovementsPage companyId={getCompanyId()}/></PageRoute>}/>

        {/* Stocktake / Cycle Counting */}
        <Route path="/inventory/stocktake" element={<PageRoute page="stocktake"><StocktakePage companyId={getCompanyId()}/></PageRoute>}/>

        {/* ============================================================
         * HR MODULE ROUTES
         *
         * Every HR page wraps itself in <Shell session={...} active="...">
         * so the sidenav is preserved when these routes are opened.
         * The `Protected` wrapper only checks token + company id; it does
         * NOT render a sidenav. The sidenav comes from <Shell> inside
         * each page component.
         *
         * HR Office pages (overview, directory, org leave flow,
         * attendance, payroll) are permission-gated per page. The
         * employee-facing self-service pages stay open to every
         * Nexus member.
         * ============================================================ */}

        <Route path="/hr" element={<PageRoute page="hr"><HRDashboardPage/></PageRoute>}/>
        <Route path="/hr/directory" element={<PageRoute page="hr_directory"><HRDirectoryPage/></PageRoute>}/>
        <Route path="/hr/leave" element={<PageRoute page="hr_leave"><HRLeaveRequestsPage/></PageRoute>}/>
        <Route path="/hr/attendance" element={<PageRoute page="hr_attendance"><HRAttendancePage/></PageRoute>}/>
        <Route path="/hr/self-service" element={<Protected><HRSelfServicePage/></Protected>}/>
        <Route path="/hr/self-service/leave" element={<Protected><HRSelfServiceLeavePage/></Protected>}/>
        <Route path="/hr/payroll" element={<PageRoute page="hr_payroll"><HRPayrollRunsPage/></PageRoute>}/>

        {/* Unknown URL: land on the first page this member can open. */}
        <Route path="*" element={<Navigate to={firstAccessiblePath()} replace/>}/>
      </Routes>

      {/* Idle session lock — inert unless the user enabled it in
          Settings > My account > Security (default OFF). */}
      <SecurityGuard/>
    </BrowserRouter>
  );
}
