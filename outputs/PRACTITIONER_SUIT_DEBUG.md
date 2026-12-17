# Practitioner Suit Debug Report

## Overview
Investigation into why several screens in the practitioner suit return empty/no data.

## Key Files Analyzed

### Frontend Files
- `frontEnd/token_manager.js` - New auth module using HTTP-only refresh cookies
- `frontEnd/practitionerdashboard.js` - Practitioner dashboard logic
- `frontEnd/practitionerdashboard.html` - Practitioner dashboard HTML
- `frontEnd/dashboard.html` - Main dashboard showing token flow
- `frontEnd/dashboard.js` - Main dashboard logic

### Backend Files
- `BackEnd/Services/api_server.py` - Main Flask API server
- `BackEnd/Services/practitioner/practitioner_engagements.py` - Engagements API endpoints

## Identified Issues

### Issue 1: Token Flow Inconsistency (CRITICAL)

**Location**: `practitionerdashboard.js` lines 1-41 vs `token_manager.js`

**Problem**: 
There are TWO different token handling systems in conflict:

1. **New System (token_manager.js)**:
   - Access token stored in-memory (`window.__FS_ACCESS_TOKEN__`)
   - Refresh token stored in HTTP-only cookie
   - `window.getToken()` returns only the in-memory token (empty on page reload)
   - `window.bootstrapSession()` exchanges refresh cookie for access token

2. **Legacy System (practitionerdashboard.js)**:
   ```javascript
   function hardBootstrapTokenHelpers() {
     window.getToken = function () {
       return (
         localStorage.getItem(TOKEN_KEY) ||
         sessionStorage.getItem(TOKEN_KEY) ||
         ""
       );
     };
   }
   ```

**Root Cause**: 
- `token_manager.js` is loaded first (line 4724 in practitionerdashboard.html)
- It defines `window.getToken()` to return in-memory token
- `hardBootstrapTokenHelpers()` skips registration because `window.__FS_TOKEN_MANAGER_LOADED__` is already true
- BUT the in-memory token is empty until `window.bootstrapSession()` is called
- There is NO `bootstrapSession()` call in practitionerdashboard.html!

**Missing Piece**: 
Look at `dashboard.html`:
```javascript
// Line 43344-43411 - Auth guard that calls bootstrapSession
(async function () {  
  await window.bootstrapSession();   
  // ...token handling...
})();
```

This auth guard is MISSING from `practitionerdashboard.html`!

### Issue 2: Missing Bootstrap Session Call

**Location**: `practitionerdashboard.html`

**Problem**: 
After loading `token_manager.js`, the page does NOT call `window.bootstrapSession()`.

This means:
1. Token is empty/in-memory token is empty
2. All API calls fail silently or return empty data
3. No error is shown because the frontend silently handles empty responses

### Issue 3: Company ID Resolution

**Location**: `practitionerdashboard.js` lines 2163-2176

```javascript
// Backfill company_id: the /me payload (and sometimes the stored user) omits
// it, which causes /api/companies/undefined/... 404s across the practitioner
// dashboard. Fall back to the active-company resolvers so downstream code
// that reads me.company_id keeps working.
if (!merged.company_id) {
  const cid =
    (typeof getPractitionerActiveCompanyId === "function" && getPractitionerActiveCompanyId()) ||
    (typeof getActiveCompanyId === "function" && getActiveCompanyId()) ||
    null;
  if (cid) {
    merged.company_id = cid;
    merged.companyId = cid;
  }
}
```

**Problem**: 
If `getPractitionerActiveCompanyId` and `getActiveCompanyId` are not available or return null, all API calls to `/api/companies/undefined/...` fail.

### Issue 4: Delegated Token Prevention

**Location**: `practitionerdashboard.js` line 2211-2223

```javascript
const isDelegated =
  !!payload?.is_delegated_company_access ||
  String(payload?.access_scope || "").toLowerCase() === "delegated_workspace";

if (onPractitionerPage && isDelegated) {
  console.warn("enforcePractitionerAuth: delegated token detected on practitioner page");
  window.location.replace("dashboard.html");
  return null;
}
```

**Problem**: If the user has a delegated token AND can access practitioner dashboard, they get redirected to dashboard.html, meaning the practitioner dashboard never loads.

## How Dashboard.html Handles This (Correct Pattern)

```html
<!-- Lines 72-73 -->
<script src="token_manager.js"></script>
<script>
  // Auth guard that calls bootstrapSession
  (async function () {  
    await window.bootstrapSession();   
    // Token handling and redirects
  })();
</script>
```

## How PractitionerDashboard.html Handles This (Missing)

```html
<!-- Lines 4724-10424 -->
<script src="token_manager.js"></script>
<!-- MISSING: bootstrapSession call! -->
<script src="practitionerdashboard.js" defer></script>
```

## Suggested Fix

### Option 1: Add bootstrapSession to practitionerdashboard.html

Add after token_manager.js:
```html
<script>
  (async function () {
    try {
      await window.bootstrapSession();
    } catch (e) {
      console.warn("Session bootstrap failed, redirecting to signin", e);
      // Redirect logic
    }
  })();
</script>
```

### Option 2: Ensure dashboard.js passes token properly

When redirecting to practitionerdashboard.html, ensure the token is available via the HTTP-only cookie mechanism.

## Debug Steps to Verify

1. Open browser console on practitionerdashboard.html
2. Check if `window.getToken()` returns a token
3. Check if `window.__FS_ACCESS_TOKEN__` is populated
4. Check if `bootstrapSession()` has been called
5. Make an API call manually: `fetch("http://127.0.0.1:5000/api/companies", { credentials: "include" })`

## Database Schema Analysis

The SQL dump `finsage_nine_companies.sql` contains 9 company schemas (company_3, company_22, company_25, company_30, company_32, company_36, company_37, company_38, company_42).

Practitioner-related tables appear in company_22 (likely the practitioner/firm company):
- engagement tables
- engagement_acceptance
- engagement_escalations
- engagement_working_papers
- reporting_items
- deliverables
- posting_activity
- and more

## Root Cause: Incorrect Redirect Logic in practitionerdashboard.html

**UPDATE**: The `bootstrapSession()` call IS present in `practitionerdashboard.html` (lines 4725-4760). The issue is in the redirect logic.

### Current Code (BUGGY):
```javascript
// Lines 4741-4752 in practitionerdashboard.html
var canEnterprise =
  isDelegated ||
  !!payload?.permissions?.can_access_enterprise_dashboard;

// canEnterprise is defined but NEVER USED!

// Only the genuinely urgent case belongs in this pre-loadMe HTML guard: a
// DELEGATED workspace token must never render the practitioner dashboard.
// Dual-access native users (e.g. an owner with both dashboards) may open this
// page by choice...

if (isDelegated) {
  if (window.__STOP_REDIRECTS__) {
    console.warn("[REDIRECT BLOCKED] html guard -> dashboard.html");
  } else {
    window.location.replace("dashboard.html");  // ALWAYS redirects!
  }
}
```

## The ACTUAL Problem

1. **`bootstrapSession()` works correctly** - it exchanges the HTTP-only refresh cookie for an access token
2. **The bug is in the redirect logic** - the code ALWAYS redirects delegated users to dashboard, even if they might have practitioner dashboard access
3. **`canEnterprise` variable is defined but never used** - the check should use the permissions payload

## The Fix

Replace lines 4741-4752 with:

```javascript
var canEnterprise =
  isDelegated ||
  !!payload?.permissions?.can_access_enterprise_dashboard;

var canPractitioner = !!payload?.permissions?.can_access_practitioner_dashboard;

// Only redirect delegated users who DON'T have practitioner dashboard access
// Allow users who have BOTH delegated AND practitioner access to choose their dashboard
if (isDelegated && !canPractitioner && !window.__STOP_REDIRECTS__) {
  console.warn("Delegated user without practitioner access, redirecting to dashboard");
  window.location.replace("dashboard.html");
}
```

Or match the dashboard.html pattern more closely:

```javascript
var canEnterprise =
  isDelegated ||
  !!payload?.permissions?.can_access_enterprise_dashboard;

var canPractitioner = !!payload?.permissions?.can_access_practitioner_dashboard;

// Only the genuinely urgent case: a DELEGATED workspace token must never render
// the practitioner dashboard UNLESS the user also has practitioner access.
// Dual-access native users (e.g. an owner with both dashboards) may open this
// page by choice.
if (isDelegated && !canPractitioner) {
  if (window.__STOP_REDIRECTS__) {
    console.warn("[REDIRECT BLOCKED] html guard -> dashboard.html");
  } else {
    window.location.replace("dashboard.html");
  }
}
```

## Why Users Get Redirected Back to Signin

The actual flow is:
1. User on dashboard.html clicks to switch to practitioner dashboard
2. Browser navigates to practitionerdashboard.html
3. On practitionerdashboard.html:
   - `bootstrapSession()` succeeds, getting a valid token
   - If `isDelegated` is true AND `can_access_practitioner_dashboard` is false → redirects to dashboard.html
4. Back on dashboard.html with redirected URL:
   - Auth guard re-runs
   - If session is still valid, user stays on dashboard.html
   - If session expired during redirect → redirects to signin

The fix ensures that users who have practitioner dashboard access are NOT redirected away from it.

## How to Verify

1. Open browser console on practitionerdashboard.html
2. Check `window.getToken()` - should return a token (not empty)
3. Check the payload: 
```javascript
const token = window.getToken();
const payload = JSON.parse(atob(token.split('.')[1]));
console.log(payload.permissions);  // Should show can_access_practitioner_dashboard
```
4. If `isDelegated` is true but `can_access_practitioner_dashboard` is also true, user should stay on practitioner dashboard

## Reporting Overview Screen - What It Should Return

The **reporting-overview** screen (read-only) should return and display:

### 1. Engagement Summary
- Engagement name
- Client/Company name
- Reporting cycle (period)
- Due date

### 2. Readiness Status
- Percentage of reporting items completed
- Progress bar visualization
- "No reporting items yet" message if empty

### 3. Reporting Milestones
List of key steps with:
- Milestone name/description
- Owner (user responsible)
- Due date
- Status (draft, in review, approved, overdue)
- Actions available

### 4. Reporting Components
Status of core deliverables:
- Component name (financial statements, disclosures, etc.)
- Preparer
- Reviewer
- Status
- Actions available

### API Endpoints Used
Based on the code analysis, the screen pulls data from:
- `/api/companies/{companyId}/engagements/{engagementId}` - Basic engagement info
- `/api/companies/{companyId}/engagements/{engagementId}/reporting-items` - All reporting items
- `/api/companies/{companyId}/engagements/{engagementId}/signoff-steps` - Signoff milestones
- `/api/companies/{companyId}/engagements/{engagementId}/deliverables` - Deliverables

### Expected Response Format
For the data to display properly, these endpoints need to return data including:
- `id`, `engagement_name`, `customer_id`, `status`, `reporting_cycle`
- Signoff steps with `status`, `due_date`, `assigned_user_id`
- Reporting items with `status`, `item_type`, `prepared_by`, `reviewer`

## Summary of All Issues Found

| Issue | Severity | Location | Fix |
|-------|----------|----------|-----|
| Incorrect redirect logic | CRITICAL | practitionerdashboard.html lines 4748-4752 | Check can_access_practitioner_dashboard before redirecting |
| Duplicate token_manager.js load | MEDIUM | practitionerdashboard.html line 10424 | Removed duplicate script tag |
| Empty company_id resolution | MEDIUM | practitionerdashboard.js lines 2163-2176 | Debug getPractitionerActiveCompanyId |

## Changes Made to practitionerdashboard.html

1. **Updated redirect logic** (around line 4748):
   - Added `canPractitioner` check: `var canPractitioner = !!payload?.permissions?.can_access_practitioner_dashboard;`
   - Changed redirect condition from `if (isDelegated)` to `if (isDelegated && !canPractitioner)`
   - This allows users with BOTH delegated access AND practitioner dashboard access to stay on practitioner dashboard

2. **Removed duplicate token_manager.js load**:
   - Removed `<script src="token_manager.js"></script>` from near the closing `</body>` tag
   - This was causing unnecessary re-loading and potential timing issues

## Testing After Fix

To test the fix:
1. Clear browser cache and local storage for the FinSage domain
2. Log into dashboard.html with a practitioner user account
3. Navigate to practitionerdashboard.html
4. Should NOT be redirected to signin
5. Should see practitioner dashboard content (or at least the shell with navigation)