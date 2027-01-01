import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { useEffect, useState } from "react";
import { Logo } from "./icons";

export interface SetupStatus {
  installed: boolean;
  can_install: boolean;
}

/** First start: installs the engine that fits this computer. */
export function Setup({ status, onDone }: { status: SetupStatus; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [line, setLine] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    const stop = listen<string>("setup-log", (e) => setLine(e.payload.trim()));
    return () => void stop.then((f) => f());
  }, []);

  const install = async () => {
    setBusy(true);
    setError("");
    setLine("Starting");
    try {
      await invoke("setup_run");
      onDone();
    } catch (e) {
      if (e !== "cancelled") setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="setup">
      <Logo size={72} />
      <h1>Set up SDx4</h1>
      {status.can_install ? (
        <>
          <p>
            SDx4 upscales pictures on your own computer. First it needs to download its engine,
            matched to your graphics card. This takes up to 6 GB of disk space and happens once.
          </p>
          <p>After that, your pictures never leave this computer.</p>
        </>
      ) : (
        <p>
          This build doesn't include the engine. Follow the development steps in the README, then
          start the app again.
        </p>
      )}
      {error && (
        <div className="card problem" role="alert">
          <strong>Setup didn't finish. Trying again continues where it stopped.</strong>
          <pre>{error}</pre>
        </div>
      )}
      {busy ? (
        <>
          <progress aria-label="Setting up" />
          <p className="log" aria-live="off">
            {line}
          </p>
          <button type="button" onClick={() => invoke("setup_cancel")}>
            Cancel
          </button>
        </>
      ) : (
        status.can_install && (
          <button type="button" className="primary" onClick={install}>
            {error ? "Try again" : "Download and set up"}
          </button>
        )
      )}
    </main>
  );
}
