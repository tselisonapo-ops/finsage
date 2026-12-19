import {BrowserRouter,Navigate,Route,Routes} from "react-router-dom";
import {useEffect,useState} from "react";
import {getCompanyId,getToken,opsApi} from "./api/api";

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
// SELF-SERVICE ACCESS GATE
//
// FinSage Nexus members without a FinSage Accounting role sign in at
// the self-service level: their own Requests page and HR > My
// Self-Service. The sidebar hides everything else (see Shell.jsx);
// this gate additionally catches those URLs when typed by hand and
// quietly returns the user to their Requests page. The backend keeps
// enforcing its permission guards regardless.
// ============================================================

function SelfServiceOnly({children}){
  const companyId=getCompanyId();
  const [level,setLevel]=useState("loading");

  useEffect(()=>{
    let alive=true;
    opsApi.session(companyId)
      .then(ctx=>{
        if(!alive) return;
        setLevel(
          ctx?.self_service || ctx?.ops_access_level==="self_service"
            ? "self_service"
            : "full"
        );
      })
      .catch(()=>{ if(alive) setLevel("full"); });
    return ()=>{alive=false;};
  },[companyId]);

  if(level==="loading") return <div className="loading-screen">Loading…</div>;
  if(level==="self_service") return <Navigate to="/requests" replace/>;
  return children;
}

// Protected + restricted to FinSage accounting (full-access) users.
function FullRoute({children}){
  return (
    <Protected>
      <SelfServiceOnly>{children}</SelfServiceOnly>
    </Protected>
  );
}

export default function App(){
  const basename=import.meta.env.PROD?"/ops":"/";

  return(
    <BrowserRouter basename={basename}>
      <Routes>
        <Route path="/signin" element={<SignInPage/>}/>
        <Route path="/accept-invite" element={<AcceptInvitePage/>}/>
        <Route path="/ops/accept-invite" element={<AcceptInvitePage/>}/>

        {/* Self-service landing: their Requests page. */}
        <Route path="/" element={<FullRoute><DashboardPage/></FullRoute>}/>

        <Route path="/setup" element={<FullRoute><SetupPage/></FullRoute>}/>

        <Route path="/people" element={<FullRoute><PeoplePage/></FullRoute>}/>
        <Route path="/organisation" element={<FullRoute><OrganisationPage/></FullRoute>}/>
        <Route path="/governance" element={<FullRoute><GovernancePage/></FullRoute>}/>

        {/* ── REQUESTS — every Nexus member (self-service included) ── */}
        <Route path="/requests" element={<Protected><RequestsPage/></Protected>}/>
        <Route path="/requests/new" element={<Protected><RequestPage/></Protected>}/>
        <Route path="/requests/:requestId" element={<Protected><RequestPage/></Protected>}/>

        <Route path="/approvals" element={<FullRoute><ApprovalsPage/></FullRoute>}/>
        <Route path="/budget" element={<FullRoute><BudgetPage/></FullRoute>}/>

        <Route path="/procurement" element={<FullRoute><ProcurementPage/></FullRoute>}/>
        <Route path="/procurement/policies" element={<FullRoute><ProcurementPoliciesPage/></FullRoute>}/>
        <Route path="/procurement/vendors" element={<FullRoute><ProcurementVendorsPage/></FullRoute>}/>
        <Route path="/procurement/settings" element={<FullRoute><ProcurementSettingsPage/></FullRoute>}/>
        <Route path="/procurement/:caseId/evaluation" element={<FullRoute><QuoteEvaluationPage/></FullRoute>}/>
        <Route path="/procurement/:caseId/award" element={<FullRoute><AwardPage/></FullRoute>}/>
        <Route path="/procurement/:caseId/purchase-order/:poId" element={<FullRoute><PurchaseOrderPage/></FullRoute>}/>
        <Route path="/procurement/:caseId/receipts/:receiptId" element={<FullRoute><ReceiptPage/></FullRoute>}/>

        {/* Phase 5 - Returns, Contracts, Dashboard */}
        <Route path="/procurement/receipts/:receiptId/returns" element={<FullRoute><ReturnsPage/></FullRoute>}/>
        <Route path="/procurement/receipts/:receiptId/returns/:returnId" element={<FullRoute><ReturnsPage/></FullRoute>}/>
        <Route path="/procurement/contracts" element={<FullRoute><ContractsPage/></FullRoute>}/>
        <Route path="/procurement/contracts/:contractId" element={<FullRoute><ContractsPage/></FullRoute>}/>
        <Route path="/procurement/dashboard" element={<FullRoute><ProcurementDashboardPage/></FullRoute>}/>

        <Route path="/accounts-payable/invoices/:invoiceId" element={<FullRoute><VendorInvoicePage/></FullRoute>}/>

        {/* ── Phase 7 Stage 2: Inquiries ── */}
        <Route path="/inquiries" element={<FullRoute><InquiriesPage/></FullRoute>}/>
        <Route path="/inquiries/:inquiryId" element={<FullRoute><InquiryDetailPage/></FullRoute>}/>

        <Route path="/finance" element={<FullRoute><FinanceOverviewPage/></FullRoute>}/>
        <Route path="/finance/my-work" element={<FullRoute><FinanceMyWorkPage/></FullRoute>}/>
        <Route path="/finance/payables/invoices" element={<FullRoute><PayablesQueuePage queue="inbox"/></FullRoute>}/>
        <Route path="/finance/payables/matching" element={<FullRoute><PayablesQueuePage queue="matching"/></FullRoute>}/>
        <Route path="/finance/payables/exceptions" element={<FullRoute><PayablesQueuePage queue="exceptions"/></FullRoute>}/>
        <Route path="/finance/payables/ready" element={<FullRoute><PayablesQueuePage queue="ready"/></FullRoute>}/>
        <Route path="/finance/payables/invoices/:invoiceId" element={<FullRoute><VendorInvoicePage/></FullRoute>}/>
        <Route path="/finance/payables/invoices/:invoiceId/payment-voucher" element={<FullRoute><PaymentVoucherPage/></FullRoute>}/>
        <Route path="/finance/payables/payment-vouchers" element={<FullRoute><PaymentVouchersPage/></FullRoute>}/>

        <Route path="/settings/company" element={<FullRoute><SettingsPage section="company"/></FullRoute>}/>
        <Route path="/settings/email" element={<FullRoute><SettingsPage section="email"/></FullRoute>}/>
        <Route path="/settings/users" element={<FullRoute><SettingsPage section="users"/></FullRoute>}/>
        <Route path="/settings" element={<FullRoute><SettingsPage/></FullRoute>}/>
        <Route path="/procurement/:caseId" element={<FullRoute><ProcurementCasePage/></FullRoute>}/>
        <Route path="/sourcing/:eventId" element={<FullRoute><ProcurementCasePage/></FullRoute>}/>

        {/* ============================================================
         * PHASE 6: INVENTORY & WAREHOUSE MANAGEMENT ROUTES
         * ============================================================ */}

        {/* Warehouse / Inventory Main Shell - Inventory Dashboard */}
        <Route path="/inventory" element={<FullRoute><WarehousePage/></FullRoute>}/>

        {/* Warehouses (sites, zones, storage locations) */}
        <Route path="/inventory/warehouses" element={<FullRoute><WarehousesPage/></FullRoute>}/>

        {/* Stock Movements (Transaction Journal) */}
        <Route path="/inventory/movements" element={<FullRoute><StockMovementsPage companyId={getCompanyId()}/></FullRoute>}/>
        <Route path="/inventory/movements/new" element={<FullRoute><StockMovementsPage companyId={getCompanyId()}/></FullRoute>}/>

        {/* Stocktake / Cycle Counting */}
        <Route path="/inventory/stocktake" element={<FullRoute><StocktakePage companyId={getCompanyId()}/></FullRoute>}/>

        {/* ============================================================
         * HR MODULE ROUTES
         *
         * Every HR page wraps itself in <Shell session={...} active="...">
         * so the sidenav is preserved when these routes are opened.
         * The `Protected` wrapper only checks token + company id; it does
         * NOT render a sidenav. The sidenav comes from <Shell> inside
         * each page component.
         *
         * Self-service members only get /hr/self-service (and the
         * leave requester page under it). The internal HR Office pages
         * (overview, directory, org leave flow, attendance, payroll)
         * stay full-access.
         * ============================================================ */}

        <Route path="/hr" element={<FullRoute><HRDashboardPage/></FullRoute>}/>
        <Route path="/hr/directory" element={<FullRoute><HRDirectoryPage/></FullRoute>}/>
        <Route path="/hr/leave" element={<FullRoute><HRLeaveRequestsPage/></FullRoute>}/>
        <Route path="/hr/attendance" element={<FullRoute><HRAttendancePage/></FullRoute>}/>
        <Route path="/hr/self-service" element={<Protected><HRSelfServicePage/></Protected>}/>
        <Route path="/hr/self-service/leave" element={<Protected><HRSelfServiceLeavePage/></Protected>}/>
        <Route path="/hr/payroll" element={<FullRoute><HRPayrollRunsPage/></FullRoute>}/>

        <Route path="*" element={<Navigate to="/" replace/>}/>
      </Routes>

      {/* Idle session lock — inert unless the user enabled it in
          Settings > My account > Security (default OFF). */}
      <SecurityGuard/>
    </BrowserRouter>
  );
}
