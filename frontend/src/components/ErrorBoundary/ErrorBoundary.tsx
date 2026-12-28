import { Component, type ErrorInfo, type ReactNode } from "react";
import { AppError, reportError } from "../../errors";
import styles from "./ErrorBoundary.module.scss";

interface ErrorBoundaryProps {
  fallbackMessage: string;
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(renderError: Error, errorInfo: ErrorInfo): void {
    reportError(new AppError("UNKNOWN_ERROR", "Unhandled render error", renderError), {
      componentStack: errorInfo.componentStack,
    });
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className={styles.fallback} role="alert">
          {this.props.fallbackMessage}
        </div>
      );
    }
    return this.props.children;
  }
}
