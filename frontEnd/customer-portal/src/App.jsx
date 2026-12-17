
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import SignInPage from "./pages/SignInPage";
import AcceptInvitePage from "./pages/AcceptInvitePage";
import DashboardPage from "./pages/DashboardPage";
import CustomerQuotations from "./pages/QuotationsPage";
import CustomerPurchaseOrders from "./pages/PurchaseOrdersPage";
import CustomerInvoices from "./pages/InvoicesPage";
import CustomerStatement from "./pages/StatementPage";
import CustomerProfile from "./pages/ProfilePage";
import CustomerInquiries from "./pages/InquiriesPage";
import CustomerInvoiceDetail from "./pages/InvoiceDetailPage";
import CustomerQuoteDetail from "./pages/QuoteDetailPage";

// Customer authentication guard
function Protected({ children }) {
  const token = localStorage.getItem("customer_token");
  const companyId = localStorage.getItem("customer_company_id");

  if (!token || !companyId) {
    return <Navigate to="/signin" replace />;
  }

  return children;
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        {/* Public routes */}
        <Route path="/signin" element={<SignInPage />} />
        <Route path="/accept-invite" element={<AcceptInvitePage />} />

        {/* Protected customer routes */}
        <Route
          path="/"
          element={<Protected><DashboardPage /></Protected>}
        />

        <Route
          path="/quotations"
          element={<Protected><CustomerQuotations /></Protected>}
        />

        <Route
          path="/quotations/:quoteId"
          element={<Protected><CustomerQuoteDetail /></Protected>}
        />

        <Route
          path="/purchase-orders"
          element={<Protected><CustomerPurchaseOrders /></Protected>}
        />

        <Route
          path="/invoices"
          element={<Protected><CustomerInvoices /></Protected>}
        />

        <Route
          path="/invoices/:invoiceId"
          element={<Protected><CustomerInvoiceDetail /></Protected>}
        />

        <Route
          path="/statement"
          element={<Protected><CustomerStatement /></Protected>}
        />

        <Route
          path="/profile"
          element={<Protected><CustomerProfile /></Protected>}
        />

        <Route
          path="/inquiries"
          element={<Protected><CustomerInquiries /></Protected>}
        />

        {/* Catch-all */}
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
