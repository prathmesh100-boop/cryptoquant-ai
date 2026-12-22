import { createContext, ReactNode, useCallback, useContext, useState } from "react";

interface Toast { id: number; text: string; kind: "ok" | "err" }
const Ctx = createContext<(text: string, kind?: "ok" | "err") => void>(() => undefined);
export const useToast = () => useContext(Ctx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = useCallback((text: string, kind: "ok" | "err" = "ok") => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x, { id, text, kind }]);
    window.setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), 5000);
  }, []);
  return (
    <Ctx.Provider value={push}>
      {children}
      <div className="fixed bottom-4 right-4 z-50 flex max-w-sm flex-col gap-2">
        {items.map((t) => (
          <div key={t.id} className={`rounded-lg border px-4 py-2 text-sm shadow-lg ${t.kind === "ok"
            ? "border-emerald-500/40 bg-emerald-950/90 text-emerald-100" : "border-red-500/40 bg-red-950/90 text-red-100"}`}>
            {t.text}
          </div>
        ))}
      </div>
    </Ctx.Provider>
  );
}
