import { Component, type ComponentType, type ReactNode } from 'react'

interface WatchProps {
  onBroken(error: unknown): void
  children: ReactNode
}

/** Says what broke inside, and leaves the rest to the guard around it, which shows what it always shows. */
class Watch extends Component<WatchProps, { broken: boolean }> {
  state = { broken: false }

  static getDerivedStateFromError() {
    return { broken: true }
  }

  componentDidCatch(error: unknown) {
    this.props.onBroken(error)
    throw error
  }

  render() {
    return this.state.broken ? null : this.props.children
  }
}

export function watched(View: ComponentType<object>, onBroken: (error: unknown) => void): ComponentType<object> {
  return function Watched(props) {
    return (
      <Watch onBroken={onBroken}>
        <View {...props} />
      </Watch>
    )
  }
}
