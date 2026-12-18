import { defineConfig } from 'vitepress'

// https://vitepress.dev/reference/site-config
export default defineConfig({
  title: 'Hallspeak Field Kit',
  description:
    'Plug-and-play offline translation kit — ThinkPad X201, GL-AR750, TL-WA1201, GS305v3',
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
          { text: '1. ThinkPad X201', link: '/setup/01-x201-server' },
          { text: '2. GL-AR750 router', link: '/setup/02-ar750-router' },
          { text: '3. TL-WA1201 Wi-Fi AP', link: '/setup/03-wa1201-wifi-ap' },
          { text: '4. GS305 switch & labels', link: '/setup/04-gs305-switch-and-labels' },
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
      copyright: 'Offline hall translation — no venue Wi-Fi required',
    },
  },
})
