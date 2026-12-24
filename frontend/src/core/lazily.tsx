import { lazy, Suspense, type ComponentType } from 'react'

/** A view that is loaded when it is first shown, so that opening Podium does not wait for it. */
export function lazily<Props extends object>(load: () => Promise<ComponentType<Props>>): ComponentType<Props> {
  // React types the props of a lazy component in a way that no generic wrapper can satisfy.
  const View = lazy(async () => ({ default: (await load()) as ComponentType<object> }))
  return function Lazy(props: Props) {
    return (
      <Suspense fallback={null}>
        <View {...props} />
      </Suspense>
    )
  }
}
