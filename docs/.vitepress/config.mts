import { defineConfig } from 'vitepress'

// https://vitepress.dev/reference/site-config
export default defineConfig({
  title: 'Hallspeak Field Kit',
  description:
    'Plug-and-play offline translation kit: laptop, router, WAP, and switch',
  base: '/event-translation-kit/',
  cleanUrls: true,
  themeConfig: {
    nav: [
      { text: 'Home', link: '/' },
      { text: 'Setup', link: '/setup/' },
      { text: 'Operation', link: '/operation/' },
    ],
    sidebar: [
      {
        text: 'Overview',
        items: [{ text: 'Home', link: '/' }],
      },
      {
        text: 'One-time setup',
        items: [
          { text: 'Overview', link: '/setup/' },
          { text: '1. Laptop', link: '/setup/01-laptop' },
          { text: '2. Router', link: '/setup/02-router' },
          { text: '3. WAP', link: '/setup/03-wap' },
          { text: '4. Switch & labels', link: '/setup/04-switch-and-labels' },
          { text: '5. Bench test & expansion', link: '/setup/05-bench-test-and-expansion' },
        ],
      },
      {
        text: 'Event operation',
        items: [
          { text: 'Operator guide', link: '/operation/' },
          { text: 'Quick card (print)', link: '/operation/quick-card' },
        ],
      },
    ],
    socialLinks: [
      {
        icon: 'github',
        link: 'https://github.com/gtsop/event-translation-kit',
      },
    ],
    search: {
      provider: 'local',
    },
    editLink: {
      pattern:
        'https://github.com/gtsop/event-translation-kit/edit/master/docs/:path',
      text: 'Edit this page',
    },
    footer: {
      message: 'Hallspeak plug-n-play field kit documentation',
      copyright: 'Offline hall translation, no venue Wi-Fi required',
    },
  },
})
