// next build 전에도 독립 타입 검사에서 CSS 모듈을 인식한다.
declare module "*.module.css" {
  const classes: Record<string, string>;
  export default classes;
}
