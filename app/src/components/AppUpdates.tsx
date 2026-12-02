import { useEffect, useState } from "react";

import { isTauri } from "../lib/engine";
import { Button } from "./ui/button";
import { Spinner } from "./ui/spinner";

type CheckResult =
  | { status: "disabled" | "current" }
  | { status: "available"; version: string };

type UpdateState =
  | CheckResult
  | { status: "checking" | "installing" }
  | { status: "check_failed" | "install_failed"; message: string };

export function AppUpdates() {
  const [state, setState] = useState<UpdateState>({ status: "disabled" });

  async function check() {
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      setState(await invoke<CheckResult>("check_app_update"));
    } catch (err) {
      setState({ status: "check_failed", message: String(err) });
    }
  }

  useEffect(() => {
    // Browser previews and cargo/tauri dev runs have no update channel.
    if (import.meta.env.PROD && import.meta.env.TAURI_ENV_PLATFORM === "windows" && isTauri) {
      void check();
    }
  }, []);

  async function install(version: string) {
    setState({ status: "installing" });
    try {
      const { invoke } = await import("@tauri-apps/api/core");
      await invoke("install_app_update", { version });
    } catch (err) {
      setState({ status: "install_failed", message: String(err) });
    }
  }

  if (state.status === "disabled") return null;
  const busy = state.status === "checking" || state.status === "installing";
  const version = "version" in state ? state.version : null;
  const statusText = {
    available: `Version ${version} is available. Export any open designs before installing.`,
    current: "Dieline Studio is up to date.",
    checking: "Checking for updates…",
    installing: "Downloading and installing…",
    check_failed: "Could not check for updates.",
    install_failed: "Could not install the update. Check again to retry.",
  }[state.status];

  return (
    <div className="space-y-2 border-t px-3 py-2">
      <p role="status" className="text-muted-foreground text-xs">
        {statusText}
        {"message" in state && <span className="mt-1 block wrap-anywhere">{state.message}</span>}
      </p>
      {busy ? (
        <Spinner className="size-3" aria-hidden />
      ) : version ? (
        <Button size="xs" variant="outline" onClick={() => void install(version)}>
          Install and restart
        </Button>
      ) : (
        <Button
          size="xs"
          variant="ghost"
          onClick={() => {
            setState({ status: "checking" });
            void check();
          }}
        >
          Check for updates
        </Button>
      )}
    </div>
  );
}
