import React, { useState, useEffect, lazy, Suspense } from "react";
import {
  HashRouter,
  Routes,
  Route,
  NavLink,
  Navigate,
  useLocation,
} from "react-router-dom";
import { MotionConfig } from "framer-motion";
import {
  LayoutDashboard,
  MessagesSquare,
  ClipboardCheck,
  Truck,
  Upload,
  ChartColumn,
  Shield,
  Calendar,
  Settings,
  LogOut,
} from "lucide-react";
import "@fontsource-variable/inter";
import "./style.css";
import "./desk.css";
import { Desk, useLoad } from "./deskState";
import api from "./api/client";
import dashboard from "./api/dashboard";
import settings from "./api/settings";
import { dispatchModeLabel } from "./shared";
import Overview from "./Overview";
const Source = lazy(() => import("./Source"));
const pages = [
  ["Overview", LayoutDashboard, Overview],
  ["Conversations", MessagesSquare, lazy(() => import("./Conversations"))],
  ["Approvals", ClipboardCheck, lazy(() => import("./Approvals"))],
  ["Dispatches", Truck, lazy(() => import("./Dispatches"))],
  ["Import", Upload, lazy(() => import("./Import"))],
  ["Analytics", ChartColumn, lazy(() => import("./Analytics"))],
  ["Alerts", Shield, lazy(() => import("./Alerts"))],
  ["Tasks", Calendar, lazy(() => import("./Tasks"))],
  ["Settings", Settings, lazy(() => import("./Settings"))],
];
class Boundary extends React.Component {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? (
      <button onClick={() => location.reload()}>Page failed · Reload</button>
    ) : (
      this.props.children
    );
  }
}
function Shell({ logout }) {
  const route = useLocation();
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [route.pathname]);
  const state = useLoad(
    async (s) => {
      const [d, c] = await Promise.all([
        dashboard.get("", {}, s),
        settings.get("", {}, s),
      ]);
      return { ...d, cfg: c.settings };
    },
    [],
    5000,
  );
  const [reaction, react] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => react(""), 2300);
    return () => clearTimeout(timer);
  }, [reaction]);
  const [notice, tell] = useState(""),
    [busy, set] = useState(false);
  useEffect(() => {
    const id = setTimeout(() => tell(""), 4200);
    return () => clearTimeout(id);
  }, [notice]);
  async function act(fn, msg = "Saved", question) {
    if (busy || (question && !confirm(question))) return;
    set(true);
    try {
      const r = await fn();
      react("happy");
      tell(msg);
      state.refresh();
      return r;
    } catch (e) {
      react("error");
      tell(e.message);
    } finally {
      set(false);
    }
  }
  const cfg = state.data?.cfg;
  return (
    <Desk.Provider value={{ state, act, busy, tell, reaction }}>
      <div className="layout">
        <nav>
          <strong>Agent Desk</strong>
          {pages.map(([name, Icon]) => (
            <NavLink
              key={name}
              end
              to={name === "Overview" ? "/" : "/" + name.toLowerCase()}
            >
              <Icon />
              {name}
            </NavLink>
          ))}
          <button
            onClick={() =>
              act(async () => {
                await api.delete("session");
                logout();
              })
            }
          >
            <LogOut />
            Sign out
          </button>
        </nav>
        <main>
          <header>
            <h1>
              {pages.find(
                ([name]) => route.pathname === "/" + name.toLowerCase(),
              )?.[0] || (route.pathname === "/" ? "Overview" : "Message")}
            </h1>
            <div className="actions">
              <span className={"pill " + (state.error ? "red" : "green")}>
                {state.error ? "Offline" : cfg ? "Connected" : "Connecting"}
              </span>
              {cfg && <span className="pill">{dispatchModeLabel(cfg.dispatch_mode)}</span>}
              {cfg && (
                <button
                  className="red"
                  onClick={() =>
                    act(
                      () => settings.patch({ kill_switch: !cfg.kill_switch }),
                      "Settings updated",
                      cfg.kill_switch
                        ? "Resume permitted deliveries?"
                        : "Stop all reply dispatches?",
                    )
                  }
                >
                  {cfg.kill_switch ? "Resume" : "Emergency Pause"}
                </button>
              )}
            </div>
          </header>
          <Suspense fallback="Loading…">
            <Routes>
              <Route path="*" element={<Navigate to="/" replace />} />
              <Route path="/messages/:id" element={<Source />} />
              {pages.map(([name, , Page]) => (
                <Route
                  key={name}
                  path={name === "Overview" ? "/" : "/" + name.toLowerCase()}
                  element={<Page />}
                />
              ))}
            </Routes>
          </Suspense>
          {notice && (
            <div role="status" className="glass toast">
              {notice}
            </div>
          )}
        </main>
      </div>
    </Desk.Provider>
  );
}
function App() {
  const [signed, set] = useState(false),
    [error, show] = useState(""),
    [waiting, wait] = useState(true);
  useEffect(() => {
    const expire = () => set(false);
    window.addEventListener("unauthorized", expire);
    api
      .get("session")
      .then(() => set(true))
      .catch(() => {})
      .finally(() => wait(false));
    return () => window.removeEventListener("unauthorized", expire);
  }, []);
  if (signed) return <Shell logout={() => set(false)} />;
  return (
    <main className="!max-w-md pt-32">
      <section className="card">
        <h1>Agent Desk</h1>
        <p>Sign in with your local owner token.</p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const field = e.currentTarget.elements.owner;
            const value = field.value;
            field.value = "";
            wait(true);
            try {
              await api.post(
                "session",
                {},
                { headers: { Authorization: "Bearer " + value } },
              );
              set(true);
              show("");
            } catch (e) {
              show(e.message);
            } finally {
              wait(false);
            }
          }}
        >
          <input
            name="owner"
            required
            type="password"
            aria-label="Owner token"
            autoComplete="off"
          />
          <button disabled={waiting} className="dark">
            Sign in
          </button>
        </form>
        <p role="alert">{error}</p>
      </section>
    </main>
  );
}

export default function Root() {
  return (
    <Boundary>
      <MotionConfig reducedMotion="user">
        <HashRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
          <App />
        </HashRouter>
      </MotionConfig>
    </Boundary>
  );
}
