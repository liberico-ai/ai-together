// Public client setting supplied at build time. Never invent a destination.
export function lbrosCard(code:string) {
  const origin=process.env.NEXT_PUBLIC_LBROS_ORIGIN;
  if(!origin||!/^https:\/\/[a-zA-Z0-9.-]+(?::[0-9]{1,5})?$/.test(origin))return undefined;
  return origin+'/tasks/'+encodeURIComponent(code);
}
