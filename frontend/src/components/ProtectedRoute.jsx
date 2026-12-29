import { Navigate } from "react-router-dom";
import { clearAuth, getToken, getUser, isTokenExpired } from "../utils/auth";

export default function ProtectedRoute({ role, children }) {
  const token = getToken();
  const user = getUser();

  if (!token || !user || isTokenExpired(token)) {
    if (token || user) {
      clearAuth();
    }
    return <Navigate to="/login" replace />;
  }

  if (role && user.role !== role) {
    return <Navigate to={user.role === "admin" ? "/admin" : "/face-verify"} replace />;
  }

  return children;
}
