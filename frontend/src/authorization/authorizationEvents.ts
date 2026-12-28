/**
 * A tiny signal from the API client to the authorization layer: "the backend just refused something". The UI may be showing a control
 * the backend no longer allows (a role changed elsewhere), so the layer re-asks the backend what this user may do. Kept free of imports so
 * the API client can use it without a cycle.
 */
type Listener = () => void;

const listeners = new Set<Listener>();

export function onAccessRefused(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function notifyAccessRefused(): void {
  listeners.forEach((listener) => listener());
}
