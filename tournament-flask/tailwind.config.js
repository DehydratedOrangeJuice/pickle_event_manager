// Tailwind build config. The CSS is built into static/tailwind.css and committed,
// so Render needs no Node. After changing classes in templates, rebuild with:
//   npm install          (once)
//   npm run build:css
// Theme colours are CSS variables (static/app.css), so one class flips the whole site to dark.
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;

module.exports = {
  // *.py too: a few class names are put together in Python (contacts.py, app.py).
  content: ['./templates/**/*.html', './static/app.js', './*.py'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        court: { 50: '#eef3f9', 100: '#dbe5f1', 600: '#1f4b7f', 700: '#13365E', 800: '#0f2c4d', 900: '#13365E' },
        paper: '#F8F8F8', ball: '#d9f99d',
        ink: v('ink'), canvas: v('canvas'), surface: v('surface'),
        slate: { 50: v('s50'), 100: v('s100'), 200: v('s200'), 300: v('s300'), 400: v('s400'),
                 500: v('s500'), 600: v('s600'), 700: v('s700'), 800: v('s800'), 900: v('s900') },
      },
    },
  },
  plugins: [],
};
