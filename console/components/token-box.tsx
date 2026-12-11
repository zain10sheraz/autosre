"use client";
import { useEffect, useState } from "react";

/** The API is read-only without a token. The token stays in this browser only. */
export function TokenBox() {
  const [token, setToken] = useState("");
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    setToken(localStorage.getItem("autosre_token") ?? "");
    setSaved(!!localStorage.getItem("autosre_token"));
  }, []);
  return (
    <form
      className="flex items-center gap-2 text-xs"
      onSubmit={(e) => {
        e.preventDefault();
        localStorage.setItem("autosre_token", token);
        setSaved(!!token);
      }}
    >
      <input
        type="password"
        value={token}
        onChange={(e) => { setToken(e.target.value); setSaved(false); }}
        placeholder="API token (for approve / start)"
        className="w-52 rounded border border-slate-700 bg-slate-950 px-2 py-1"
      />
      <button className="rounded bg-slate-700 px-2 py-1 hover:bg-slate-600">{saved ? "saved" : "save"}</button>
    </form>
  );
}
