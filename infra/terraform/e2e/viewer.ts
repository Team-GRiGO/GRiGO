/** Parse the dedicated CloudFront viewer. Signatures are checked by CloudFront. */
const cookieNames = [
  "CloudFront-Policy", "CloudFront-Signature", "CloudFront-Key-Pair-Id", "CloudFront-Hash-Algorithm",
] as const;
const production = new Set(["grigo.site", "www.grigo.site", "api.grigo.site", "origin.grigo.site"]);
const distribution = /^https:\/\/d[a-z0-9]{6,50}\.cloudfront\.net\/?$/;
const WEEK = 7 * 24 * 60 * 60;

function requireValue(ok: unknown): asserts ok {
  if (!ok) throw new Error("Invalid viewer configuration");
}

export function target(raw: string | undefined) {
  try {
    requireValue(raw && /^https:\/\/[a-zA-Z0-9.-]+(:[0-9]+)?\/?$/.test(raw));
    const origin = new URL(raw);
    const name = origin.hostname.replace(/\.+$/, "");
    requireValue(!production.has(name));
    const signed = name === "cloudfront.net" || name.endsWith(".cloudfront.net");
    requireValue(!signed || distribution.test(raw));
    return { origin, signed };
  } catch {
    throw new Error("An isolated HTTPS origin is required");
  }
}

function decode(value: string) {
  requireValue(/^[A-Za-z0-9~-]+_{0,2}$/.test(value));
  const plain = value.replaceAll("-", "+").replaceAll("~", "/").replaceAll("_", "=");
  const bytes = Buffer.from(plain, "base64");
  requireValue(bytes.toString("base64") === plain);
  return bytes;
}

// Cookie and policy fields have no spaces or escaped characters. Round-tripping
// also rejects repeated JSON keys before accepting a single resource or expiry.
function parse(raw: string) {
  const value = JSON.parse(raw);
  requireValue(JSON.stringify(value) === raw.replace(/[ \t\n\r]/g, ""));
  return value;
}

export function viewerState(endpoint: string | undefined, raw: string | undefined,
                            now = Math.floor(Date.now() / 1000)) {
  const { signed, origin } = target(endpoint);
  if (!signed) {
    requireValue(raw === undefined);
    return undefined;
  }
  try {
    requireValue(raw && raw.length <= 8192);
    const values = parse(raw);
    requireValue(Object.keys(values).length === cookieNames.length &&
      cookieNames.every(name => typeof values[name] === "string" && values[name].length <= 3800));
    requireValue(values["CloudFront-Hash-Algorithm"] === "SHA256" &&
      /^[A-Z0-9]{8,64}$/.test(values["CloudFront-Key-Pair-Id"]));
    const signature = decode(values["CloudFront-Signature"]);
    requireValue(signature.length === 256 || signature.length === 64 ||
      (signature.length >= 68 && signature.length <= 72));
    const policy = parse(new TextDecoder("utf-8", { fatal: true }).decode(decode(values["CloudFront-Policy"])));
    requireValue(Object.keys(policy).length === 1 &&
      Array.isArray(policy.Statement) && policy.Statement.length === 1);
    const [statement] = policy.Statement;
    requireValue(Object.keys(statement).length === 2 && statement.Resource === origin.origin + "/*" &&
      Object.keys(statement.Condition).length === 1 && Object.keys(statement.Condition.DateLessThan).length === 1);
    const expires = statement.Condition.DateLessThan["AWS:EpochTime"];
    requireValue(Number.isSafeInteger(expires) && now < expires && expires <= now + WEEK);
    return {
      cookies: cookieNames.map(name => ({
        name, value: values[name] as string, domain: origin.hostname, path: "/", expires,
        secure: true, httpOnly: true, sameSite: "Lax" as const,
      })),
      origins: [],
    };
  } catch {
    // JSON.parse errors can contain the rejected secret.
    throw new Error("Missing, invalid or expired CloudFront viewer");
  }
}
