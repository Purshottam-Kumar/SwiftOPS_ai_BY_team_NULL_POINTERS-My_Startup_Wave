import type { CSSProperties } from 'react'

export type CircularCarouselItem = {
  src: string
  alt?: string
  title?: string
  subtitle?: string
  [key: string]: unknown
}

export type CircularCarouselProps<T extends CircularCarouselItem = CircularCarouselItem> = {
  items?: T[]
  preset?: 'cylinder' | 'orbit' | 'wheel' | 'panorama'
  intro?: 'rise' | 'none' | 'fade'
  cardWidth?: number
  aspectRatio?: number
  gap?: number
  curve?: number
  tilt?: number
  perspective?: number
  autoplay?: 'drift' | 'step' | 'off'
  speed?: number
  interval?: number
  direction?: 'left' | 'right'
  draggable?: boolean
  momentum?: number
  snap?: boolean
  pauseOnHover?: boolean
  focusOnClick?: boolean
  parallax?: number
  stretch?: number
  depthFade?: number
  fadeColor?: string
  innerShade?: number
  cornerRadius?: number
  captions?: boolean
  onChange?: (index: number, item: T) => void
  onItemClick?: (item: T, index: number) => void
  className?: string
  style?: CSSProperties
}

declare function CircularCarousel<T extends CircularCarouselItem = CircularCarouselItem>(
  props: CircularCarouselProps<T>,
): React.ReactNode

export default CircularCarousel
