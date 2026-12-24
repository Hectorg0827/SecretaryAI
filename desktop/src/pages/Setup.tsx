/**
 * QB Desktop Onboarding Wizard
 *
 * Step flow:
 *  1. Check — detect whether QuickBooks Desktop is installed
 *  2. Consent — owner explicitly starts the provider authorization session
 *  3. Authorize — open the HTTPS provider page in the system browser
 *  4. Done — report connection activation; first data sync still needs proof
 */
import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-shell";
import { authFetch } from "../auth";
import { tr, useT } from "../i18n";
import QbDesktopHelper, { safeAuthFlowUrl } from "../components/QbDesktopHelper";

// ── API base ──────────────────────────────────────────────────────────────────
// Uses the shared vault-backed client (token from the OS credential store),
// with automatic 401 refresh — not localStorage.

async function apiFetch(path: string, opts?: RequestInit) {
  const res = await authFetch(path, opts);
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `HTTP ${res.status}`);
  }
  return res.json();
}

// ── Types ──────────────────────────────────────────────────────────────────────

type Step = "checking" | "not_found" | "connect" | "starting" | "open" | "authorize" | "done" | "error";

interface StatusResp {
  connected: boolean;
  status: "connected" | "pending" | "error";
  message: string;
}

interface GuidanceResp {
  instruction: string;
  detected_state: string;
  needs_action: boolean;
}

// ── Main wizard ───────────────────────────────────────────────────────────────

interface SetupProps {
  /** Called when QB is confirmed connected so the parent can navigate away. */
  onComplete?: () => void;
  /** Go to the dashboard without connecting QuickBooks Desktop. */
  onSkip?: () => void;
  onSignOut?: () => Promise<void>;
}

export default function Setup({ onComplete, onSkip, onSignOut }: SetupProps = {}) {
  const { t } = useT();
  const [step, setStep] = useState<Step>("checking");
  const [authFlowUrl, setAuthFlowUrl] = useState<string>("");
  const [statusMessage, setStatusMessage] = useState<string>("");
  const [guidance, setGuidance] = useState<GuidanceResp | null>(null);
  const [error, setError] = useState<string>("");
  const [signOutFailed, setSignOutFailed] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const guidanceRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // ── Step 1: Detect QB on first render ──────────────────────────────────────
  useEffect(() => {
    detectQB();
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      if (guidanceRef.current) clearInterval(guidanceRef.current);
      // Always end any active screen-capture session on unmount.
      invoke("deactivate_computer_use").catch(() => {});
    };
  }, []);

  function stopGuidance() {
    if (guidanceRef.current) {
      clearInterval(guidanceRef.current);
      guidanceRef.current = null;
    }
    invoke("deactivate_computer_use").catch(() => {});
  }

  async function detectQB() {
    setStep("checking");
    try {
      const installed: boolean = await invoke("check_qb_installed");
      if (installed) {
        // Detection is read-only. Provisioning a Conductor EndUser must wait for
        // an explicit click from the authorized owner.
        setStep("connect");
      } else {
        setStep("not_found");
      }
    } catch {
      setError(tr('setup.errVerify'));
      setStep("error");
    }
  }

  // ── Step 2: Create Conductor EndUser + get authFlowUrl ────────────────────
  async function startSetup() {
    setStep("starting");
    setError("");
    try {
      const data = await apiFetch("/api/setup/qb-desktop/start", { method: "POST" });
      const url = safeAuthFlowUrl(data.auth_flow_url);
      if (!url) throw new Error(tr('setup.errUnsafe'));
      setAuthFlowUrl(url);
      setStep("open");
    } catch (e: any) {
      setError(e.message ?? tr('setup.errStart'));
      setStep("error");
    }
  }

  // ── Step 3: User clicked "Open setup" — launch Conductor auth flow ─────────
  async function openAuthFlow() {
    if (!authFlowUrl) return;
    try {
      // Open in the system browser, never inside a privileged Tauri webview.
      await open(authFlowUrl);
      setStep("authorize");
      startPolling();
      startGuidancePolling();
    } catch {
      setError(tr('setup.errOpen'));
      setStep("error");
    }
  }

  // ── Poll backend every 5 s for connection confirmation ────────────────────
  function startPolling() {
    let failures = 0;
    pollRef.current = setInterval(async () => {
      try {
        const status: StatusResp = await apiFetch("/api/setup/qb-desktop/status");
        failures = 0;
        setStatusMessage(status.message);
        if (status.status === "error") {
          if (pollRef.current) clearInterval(pollRef.current);
          stopGuidance();
          setError(status.message || tr('setup.errProvider'));
          setStep("error");
          return;
        }
        if (status.connected) {
          if (pollRef.current) clearInterval(pollRef.current);
          stopGuidance();
          setStep("done");
        }
      } catch {
        failures += 1;
        if (failures >= 3) {
          if (pollRef.current) clearInterval(pollRef.current);
          stopGuidance();
          setError(tr('setup.errRepeated'));
          setStep("error");
        }
      }
    }, 5000);
  }

  // ── Poll every 15 s for AI visual guidance ────────────────────────────────
  // Screen capture is OFF by default. It only starts here, after the user has
  // opted into AI setup guidance by reaching this step and confirming, and it
  // auto-stops (inactivity timeout in Rust + explicit stop below).
  async function startGuidancePolling() {
    const consented = window.confirm(tr('setup.consent'));
    if (!consented) return;

    const activated = await invoke<boolean>("activate_computer_use").catch(() => false);
    if (!activated) return;

    guidanceRef.current = setInterval(async () => {
      try {
        const screenshotB64: string = await invoke("capture_screen");
        const resp: GuidanceResp = await apiFetch("/api/setup/qb-desktop/guidance", {
          method: "POST",
          body: JSON.stringify({
            screenshot_b64: screenshotB64,
            step: "QuickBooks Web Connector authorization and password entry",
          }),
        });
        setGuidance(resp);
        if (!resp.needs_action) stopGuidance();
      } catch {
        // Guidance is best-effort — don't show errors
      }
    }, 15000);
  }

  // ── Render ─────────────────────────────────────────────────────────────────
  return (
    <div style={styles.container}>
      <div style={styles.card}>
        <div style={styles.logo}>Lion BI</div>
        <h1 style={styles.title}>{t('setup.title')}</h1>

        {step === "checking" && (
          <WizardStep
            icon="🔍"
            heading={t('setup.checking')}
            body={t('setup.checkingBody')}
            showSpinner
          />
        )}

        {step === "not_found" && (
          <WizardStep
            icon="⚠️"
            heading={t('setup.notFound')}
            body={t('setup.notFoundBody')}
          >
            <button style={styles.btnSecondary} onClick={() => open("https://quickbooks.intuit.com/desktop/")}>
              {t('setup.download')}
            </button>
            <button style={styles.btnPrimary} onClick={detectQB}>
              {t('setup.tryAgain')}
            </button>
          </WizardStep>
        )}

        {step === "connect" && (
          <WizardStep
            icon="🔗"
            heading={t('setup.connect')}
            body={t('setup.connectBody')}
          >
            <button style={styles.btnPrimary} onClick={startSetup}>
              {t('setup.start')}
            </button>
            {/* One-click path: opens the same authorization page, also starts
                the bundled QuickBooks helper, and waits for the connection. */}
            <QbDesktopHelper onConnected={() => setStep("done")} />
          </WizardStep>
        )}

        {step === "starting" && (
          <WizardStep icon="⏳" heading={t('setup.preparing')} body={t('setup.preparingBody')} showSpinner />
        )}

        {step === "open" && (
          <WizardStep
            icon="🔗"
            heading={t('setup.ready')}
            body={t('setup.readyBody')}
          >
            <div style={styles.steps}>
              <StepBadge n={1} text={t('setup.step1')} />
              <StepBadge n={2} text={t('setup.step2')} />
              <StepBadge n={3} text={t('setup.step3')} />
              <StepBadge n={4} text={t('setup.step4')} />
            </div>
            <button style={styles.btnPrimary} onClick={openAuthFlow}>
              {t('setup.open')}
            </button>
          </WizardStep>
        )}

        {step === "authorize" && (
          <WizardStep
            icon="⏳"
            heading={t('setup.waiting')}
            body={statusMessage || t('setup.waitingBody')}
            showSpinner
          >
            {guidance && (
              <div style={styles.guidanceBox}>
                <div style={styles.guidanceLabel}>{t('setup.assistant')}</div>
                <div style={styles.guidanceText}>{guidance.instruction}</div>
                {guidance.detected_state && (
                  <div style={styles.guidanceState}>{t('setup.iCanSee', { state: guidance.detected_state })}</div>
                )}
              </div>
            )}
            <button style={styles.btnSecondary} onClick={openAuthFlow}>
              {t('setup.reopen')}
            </button>
          </WizardStep>
        )}

        {step === "done" && (
          <WizardStep
            icon="✅"
            heading={t('setup.done')}
            body={t('setup.doneBody')}
          >
            <button style={styles.btnPrimary} onClick={() => onComplete ? onComplete() : window.location.replace("/")}>
              {t('setup.continue')}
            </button>
          </WizardStep>
        )}

        {step === "error" && (
          <WizardStep
            icon="❌"
            heading={t('setup.error')}
            body={error || t('setup.errorBody')}
          >
            <button style={styles.btnPrimary} onClick={detectQB}>
              {t('setup.tryAgain')}
            </button>
          </WizardStep>
        )}

        {step !== "done" && (onSkip || onSignOut) && (
          <div style={{ display: "flex", gap: "10px", marginTop: "24px" }}>
            {onSkip && <button style={styles.btnSecondary} onClick={onSkip}>{t('setup.skip')}</button>}
            {onSignOut && (
              <button style={styles.btnSecondary}
                onClick={() => { setSignOutFailed(false); onSignOut().catch(() => setSignOutFailed(true)); }}>
                {t('dash.signOut')}
              </button>
            )}
          </div>
        )}
        {signOutFailed && <p role="alert" style={styles.stepBody}>{t('dash.signOutFailed')}</p>}
      </div>
    </div>
  );
}

// ── Sub-components ────────────────────────────────────────────────────────────

function WizardStep({
  icon,
  heading,
  body,
  showSpinner,
  children,
}: {
  icon: string;
  heading: string;
  body: string;
  showSpinner?: boolean;
  children?: React.ReactNode;
}) {
  return (
    <div style={styles.stepContainer}>
      <div style={styles.icon}>{icon}</div>
      <h2 style={styles.stepHeading}>{heading}</h2>
      <p style={styles.stepBody}>{body}</p>
      {showSpinner && <div style={styles.spinner} />}
      {children && <div style={styles.actions}>{children}</div>}
    </div>
  );
}

function StepBadge({ n, text }: { n: number; text: string }) {
  return (
    <div style={styles.stepBadge}>
      <span style={styles.stepNum}>{n}</span>
      <span style={styles.stepText}>{text}</span>
    </div>
  );
}

// ── Styles ────────────────────────────────────────────────────────────────────

const styles: Record<string, React.CSSProperties> = {
  container: {
    minHeight: "100vh",
    background: "linear-gradient(135deg, #0f172a 0%, #1e293b 100%)",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    fontFamily: "'Inter', system-ui, sans-serif",
    padding: "24px",
  },
  card: {
    background: "#fff",
    borderRadius: "16px",
    padding: "48px 40px",
    maxWidth: "480px",
    width: "100%",
    boxShadow: "0 25px 50px rgba(0,0,0,0.4)",
  },
  logo: {
    fontSize: "13px",
    fontWeight: 700,
    letterSpacing: "0.12em",
    textTransform: "uppercase" as const,
    color: "#6366f1",
    marginBottom: "8px",
  },
  title: {
    fontSize: "22px",
    fontWeight: 700,
    color: "#0f172a",
    margin: "0 0 32px",
  },
  stepContainer: {
    display: "flex",
    flexDirection: "column" as const,
    alignItems: "center",
    textAlign: "center" as const,
    gap: "12px",
  },
  icon: { fontSize: "48px", lineHeight: 1 },
  stepHeading: {
    fontSize: "18px",
    fontWeight: 600,
    color: "#0f172a",
    margin: 0,
  },
  stepBody: {
    fontSize: "14px",
    color: "#64748b",
    lineHeight: 1.6,
    margin: "0 0 8px",
    maxWidth: "360px",
  },
  spinner: {
    width: "28px",
    height: "28px",
    border: "3px solid #e2e8f0",
    borderTop: "3px solid #6366f1",
    borderRadius: "50%",
    animation: "spin 1s linear infinite",
    margin: "8px auto",
  },
  actions: {
    display: "flex",
    flexDirection: "column" as const,
    gap: "10px",
    width: "100%",
    marginTop: "8px",
  },
  btnPrimary: {
    background: "#6366f1",
    color: "#fff",
    border: "none",
    borderRadius: "8px",
    padding: "12px 24px",
    fontSize: "14px",
    fontWeight: 600,
    cursor: "pointer",
    width: "100%",
  },
  btnSecondary: {
    background: "transparent",
    color: "#6366f1",
    border: "1.5px solid #6366f1",
    borderRadius: "8px",
    padding: "11px 24px",
    fontSize: "14px",
    fontWeight: 600,
    cursor: "pointer",
    width: "100%",
  },
  steps: {
    display: "flex",
    flexDirection: "column" as const,
    gap: "8px",
    width: "100%",
    textAlign: "left" as const,
    background: "#f8fafc",
    borderRadius: "10px",
    padding: "16px",
    marginTop: "4px",
  },
  stepBadge: {
    display: "flex",
    alignItems: "center",
    gap: "10px",
  },
  stepNum: {
    background: "#6366f1",
    color: "#fff",
    borderRadius: "50%",
    width: "22px",
    height: "22px",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    fontSize: "12px",
    fontWeight: 700,
    flexShrink: 0,
  },
  stepText: {
    fontSize: "13px",
    color: "#374151",
    lineHeight: 1.4,
  },
  guidanceBox: {
    background: "#eff6ff",
    border: "1.5px solid #bfdbfe",
    borderRadius: "10px",
    padding: "14px 16px",
    textAlign: "left" as const,
    width: "100%",
    marginTop: "4px",
  },
  guidanceLabel: {
    fontSize: "11px",
    fontWeight: 700,
    letterSpacing: "0.08em",
    textTransform: "uppercase" as const,
    color: "#3b82f6",
    marginBottom: "6px",
  },
  guidanceText: {
    fontSize: "14px",
    color: "#1e40af",
    lineHeight: 1.5,
    fontWeight: 500,
  },
  guidanceState: {
    fontSize: "12px",
    color: "#64748b",
    marginTop: "6px",
    fontStyle: "italic",
  },
};
