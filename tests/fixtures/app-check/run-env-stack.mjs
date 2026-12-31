import { createServer } from "node:http";
import { parseTotpSecret, totpCode } from "../../../skills/brief-to-merge/scripts/app-check/lib.ts";

const [port, encoded] = process.argv.slice(2);
const [password, seed, offset] = JSON.parse(Buffer.from(encoded, "base64").toString("utf8"));
const key = parseTotpSecret(seed);
createServer(async (req, res) => {
  if (req.method === "GET") return res.end("ready");
  let body = "";
  for await (const chunk of req) body += chunk;
  const { pass, code } = JSON.parse(body);
  const now = Date.now() + Number(offset);
  const codes = [now, now - 1000].map((time) => totpCode(key, time));
  res.statusCode = pass === password && codes.includes(code) ? 204 : 401;
  res.end();
}).listen(Number(port), "127.0.0.1");
