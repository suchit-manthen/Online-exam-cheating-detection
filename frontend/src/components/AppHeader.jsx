import { useState } from "react";
import { useNavigate } from "react-router-dom";
import * as auth from "../utils/auth";
import BrandLogo from "./BrandLogo";
import { LogOutIcon } from "./Icons";

export default function AppHeader({ sectionLabel = "Proctoring", brandTo = "/admin", leftSlot = null }) {
  const navigate = useNavigate();
  const [signingOut, setSigningOut] = useState(false);
  const user = auth.getUser();
  const email = user?.email || "";
  const initials = email ? email.slice(0, 2).toUpperCase() : "SE";

  const handleLogout = async () => {
    if (signingOut) return;
    setSigningOut(true);
    try {
      await auth.logoutUser();
    } finally {
      auth.clearAuth();
      setSigningOut(false);
      navigate("/", { replace: true });
    }
  };

  return (
    <header className="app-header">
      <div className="app-header__left">
        {leftSlot}
        <BrandLogo to={brandTo} sectionLabel={sectionLabel} />
      </div>

      <div className="header-actions">
        {email && (
          <div className="user-pill" title={email} aria-label={`Signed in as ${email}`}>
            <span className="user-avatar" aria-hidden="true">
              {initials}
            </span>
            <span className="user-pill__email">{email}</span>
          </div>
        )}
        <button
          type="button"
          className="btn btn--secondary btn--sm header-signout-btn"
          onClick={handleLogout}
          disabled={signingOut}
        >
          <LogOutIcon size={15} />
          <span>{signingOut ? "Signing out..." : "Sign out"}</span>
        </button>
      </div>
    </header>
  );
}
