import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import ProtectedRoute from "./components/ProtectedRoute";
import Landing from "./pages/Landing";

const Login = lazy(() => import("./pages/Login"));
const FaceVerify = lazy(() => import("./pages/FaceVerify"));
const Exam = lazy(() => import("./pages/Exam"));
const AdminDashboard = lazy(() => import("./pages/AdminDashboard"));
const AttemptDetails = lazy(() => import("./pages/AttemptDetails"));
const LtiCallback = lazy(() => import("./pages/LtiCallback"));
const SharedReport = lazy(() => import("./pages/SharedReport"));

function RouteFallback() {
  return (
    <div className="page-shell" style={{ alignItems: "center", justifyContent: "center", padding: "2rem" }}>
      <div className="spinner" role="status" aria-label="Loading page" />
    </div>
  );
}

function App() {
  return (
    <Suspense fallback={<RouteFallback />}>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<Login />} />
        <Route
          path="/face-verify"
          element={
            <ProtectedRoute role="student">
              <FaceVerify />
            </ProtectedRoute>
          }
        />
        <Route
          path="/exam"
          element={
            <ProtectedRoute role="student">
              <Exam />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin"
          element={
            <ProtectedRoute role="admin">
              <AdminDashboard />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/attempt/:id"
          element={
            <ProtectedRoute role="admin">
              <AttemptDetails />
            </ProtectedRoute>
          }
        />
        <Route
          path="/admin/attempts/:id"
          element={
            <ProtectedRoute role="admin">
              <AttemptDetails />
            </ProtectedRoute>
          }
        />
        <Route path="/report/:token" element={<SharedReport />} />
        <Route path="/lti/callback" element={<LtiCallback />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Suspense>
  );
}

export default App;
