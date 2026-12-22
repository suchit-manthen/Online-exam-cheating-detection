import { Link, useNavigate } from "react-router-dom";
import { clearAuth, getUser } from "../utils/auth";
import { LogOutIcon, ShieldCheckIcon } from "./Icons";

export default function AppHeader({ sectionLabel = "Proctoring", brandTo = "/admin" }) {
  const navigate = useNavigate();
  const user = getUser();
  const email = user?.email || "";
  const initials = email ? email.slice(0, 2).toUpperCase() : "SE";

  const handleLogout = () => {
    clearAuth();
    navigate("/", { replace: true });
  };

  return (
    <header className="app-header">
      <Link to={brandTo} className="brand-link">
        <span className="brand-mark">
          <ShieldCheckIcon size={18} />
        </span>
        <span>SecureExam</span>
        {sectionLabel && <span className="brand-tag">{sectionLabel}</span>}
      </Link>

      <div className="header-actions">
        {email && (
          <div className="user-pill" title={email}>
            <span className="user-avatar" aria-hidden="true">
              {initials}
            </span>
            <span>{email}</span>
          </div>
        )}
        <button type="button" className="btn btn--secondary btn--sm" onClick={handleLogout}>
          <LogOutIcon size={15} />
          <span>Sign out</span>
        </button>
      </div>
    </header>
  );
}
