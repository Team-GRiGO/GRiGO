// next-env.d.ts exists only after a build, so a fresh checkout needs this for image imports.
/// <reference types="next/image-types/global" />

// CSS modules also need a declaration before Next generates next-env.d.ts.
declare module "*.module.css" {
  const classes: Readonly<Record<string, string>>;
  export default classes;
}
