/** File metadata is not content identity. Keep retries stable for the same File,
 * but never reuse another selection's upload, even if its metadata matches. */
export function attachmentIdentity() {
  const identities = new WeakMap<File, number>();
  let next = 0;
  return (site: string, file: File): string => {
    let id = identities.get(file);
    if (id === undefined) {
      id = ++next;
      identities.set(file, id);
    }
    return JSON.stringify([site, id]);
  };
}
