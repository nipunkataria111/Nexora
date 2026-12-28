import { Suspense } from "react";
import { Provider } from "react-redux";
import { createBrowserRouter, RouterProvider } from "react-router";
import { AuthProvider } from "./auth/AuthProvider";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { routes } from "./router/routes";
import { store } from "./store/store";

const router = createBrowserRouter(routes);

export function App() {
  return (
    <ErrorBoundary fallbackMessage="Something went wrong. Try refreshing.">
      <Provider store={store}>
        <AuthProvider>
          <Suspense fallback={null}>
            <RouterProvider router={router} />
          </Suspense>
        </AuthProvider>
      </Provider>
    </ErrorBoundary>
  );
}
