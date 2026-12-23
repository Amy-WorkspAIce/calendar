import { useEffect, useRef, useState } from "react";
import type { Scope } from "../api";

type Ask = { title: string; verb: string; done: (s: Scope | null) => void };
let show: ((a: Ask) => void) | null = null;

/** Ask which occurrences of a repeating event a change is for: this one, this and later ones,
 * or all. Resolves null when cancelled. Rendered by ``<ScopeHost />``. */
export function chooseScope(title: string, verb = "Change"): Promise<Scope | null> {
  return new Promise((resolve) => {
    if (!show) return resolve(null);
    show({ title, verb, done: resolve });
  });
}

export function ScopeHost() {
  const [ask, setAsk] = useState<Ask | null>(null);
  const [scope, setScope] = useState<Scope>("one");
  const ref = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    show = (a) => {
      setScope("one");
      setAsk(a);
    };
    return () => {
      show = null;
    };
  }, []);

  useEffect(() => {
    if (ask && ref.current && !ref.current.open) ref.current.showModal();
  }, [ask]);

  const finish = (value: Scope | null) => {
    ref.current?.close();
    ask?.done(value);
    setAsk(null);
  };

  if (!ask) return null;
  const options: [Scope, string][] = [
    ["one", "This event"],
    ["following", "This and following events"],
    ["all", "All events"],
  ];
  return (
    <dialog ref={ref} className="app-dialog scope-dialog" onCancel={(e) => (e.preventDefault(), finish(null))}>
      <form
        method="dialog"
        onSubmit={(e) => {
          e.preventDefault();
          finish(scope);
        }}
      >
        <h2>{ask.title}</h2>
        <fieldset className="scope-options">
          {options.map(([value, label]) => (
            <label key={value} className="check">
              <input type="radio" name="scope" checked={scope === value} onChange={() => setScope(value)} autoFocus={value === "one"} />
              {label}
            </label>
          ))}
        </fieldset>
        <div className="app-dialog-buttons">
          <button type="button" className="secondary" onClick={() => finish(null)}>
            Cancel
          </button>
          <button type="submit" className="primary">
            {ask.verb}
          </button>
        </div>
      </form>
    </dialog>
  );
}
