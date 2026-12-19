/** What the server calls a person who never gave a name (`member_name`): never their email. */
export const NO_NAME = 'Someone'

/** A diary's owner inside a sentence: "Ask Sam to…", or "Ask the owner to…" without a name. */
export function ownerLabel(name: string | null | undefined): string {
  return name && name !== NO_NAME ? name : 'the owner'
}
