import { Navigate, Route, Routes } from "react-router-dom";
import ProtectedRoute from "./components/ProtectedRoute";
import Landing from "./pages/Landing";
import Login from "./pages/Login";
import FaceVerify from "./pages/FaceVerify";
import Exam from "./pages/Exam";
import AdminDashboard from "./pages/AdminDashboard";
import AttemptDetails from "./pages/AttemptDetails";
import LtiCallback from "./pages/LtiCallback";
import SharedReport from "./pages/SharedReport";

function App() {
  return (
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
  );
}

export default App;
