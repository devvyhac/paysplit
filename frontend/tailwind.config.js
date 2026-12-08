/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'sans-serif'],
      },
      colors: {
        paysplit: {
          bg: '#FBFDFF',
          sky: '#24A0ED',
          skyHover: '#1B8CD4',
          ice: '#F4F9FF',
          border: '#E4E4E4',
          dark: '#061523',
        },
      },
      boxShadow: {
        card: '0 1px 2px 0 rgba(16, 24, 40, 0.03)',
        modal: '0 24px 48px -12px rgba(15, 23, 42, 0.18)',
      },
    },
  },
  plugins: [],
};
