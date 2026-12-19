/** Design tokens live as CSS variables in static/src/app.css so light/dark switch without rebuilding. */
const token = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

module.exports = {
  darkMode: ["class"],
  content: ["./templates/**/*.html", "./apps/**/templates/**/*.html", "./apps/**/*.py", "./static/js/**/*.js"],
  theme: {
    extend: {
      colors: {
        primary: { DEFAULT: token("primary"), hover: token("primary-hover"), soft: token("primary-soft"), on: token("on-primary") },
        ink: token("ink"),
        muted: token("muted"),
        page: token("bg"),
        surface: token("surface"),
        line: token("border"),
        sidebar: token("sidebar"),
        success: token("success"),
        warning: token("warning"),
        danger: token("danger"),
        info: token("info"),
      },
      fontFamily: {
        sans: ['"IBM Plex Sans"', '"IBM Plex Sans Arabic"', "system-ui", "sans-serif"],
      },
      fontSize: {
        xs: ["12px", "16px"],
        sm: ["13px", "20px"],
        base: ["14px", "22px"],
        lg: ["16px", "24px"],
        xl: ["20px", "28px"],
        "2xl": ["24px", "32px"],
        "3xl": ["28px", "36px"],
      },
      borderRadius: { DEFAULT: "6px", md: "6px", lg: "8px" },
      boxShadow: {
        card: "0 1px 2px rgb(20 33 43 / 0.04)",
        pop: "0 8px 24px rgb(20 33 43 / 0.12)",
      },
    },
  },
  plugins: [require("@tailwindcss/forms")({ strategy: "class" })],
};
