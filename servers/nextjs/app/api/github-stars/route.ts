import { NextResponse } from "next/server";

const GITHUB_REPOSITORY_API_URL =
  "https://api.github.com/repos/anneshabiswaas22-collab/rj-gamma";

type GitHubRepositoryResponse = {
  stargazers_count?: unknown;
};

export const dynamic = "force-dynamic";

export async function GET() {
  if (process.env.ENABLE_GITHUB_STARS !== "true") {
    return NextResponse.json({ stars: null });
  }
  try {
    const response = await fetch(GITHUB_REPOSITORY_API_URL, {
      headers: {
        Accept: "application/vnd.github+json",
        "User-Agent": "rj-gamma-dashboard",
      },
      next: { revalidate: 3600 },
    });

    if (response.status === 404) return NextResponse.json({ stars: null });
    if (!response.ok) {
      return NextResponse.json(
        { error: "Failed to fetch GitHub stars" },
        { status: 502 }
      );
    }

    const data = (await response.json()) as GitHubRepositoryResponse;

    if (typeof data.stargazers_count !== "number") {
      return NextResponse.json(
        { error: "Invalid GitHub repository response" },
        { status: 502 }
      );
    }

    return NextResponse.json({ stars: data.stargazers_count });
  } catch {
    return NextResponse.json(
      { error: "Failed to fetch GitHub stars" },
      { status: 502 }
    );
  }
}
