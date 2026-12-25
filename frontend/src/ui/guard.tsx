import { Component, Suspense, type ErrorInfo, type ReactNode } from 'react'

interface GuardProps {
  children: ReactNode
  /** Shown instead when it breaks. Nothing by default. */
  fallback?: ReactNode
  /** A new value tries again. */
  retry?: unknown
}

/** Keeps a mistake where it happened: one broken piece must not take the whole window with it. */
export class Guard extends Component<GuardProps, { broken: boolean; retry: unknown }> {
  state = { broken: false, retry: this.props.retry }

  static getDerivedStateFromProps({ retry }: GuardProps, state: { retry: unknown }) {
    return retry === state.retry ? null : { broken: false, retry }
  }

  static getDerivedStateFromError() {
    return { broken: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('A part of the window could not be shown', error, info.componentStack)
  }

  render() {
    return this.state.broken ? (this.props.fallback ?? null) : <Suspense fallback={null}>{this.props.children}</Suspense>
  }
}
