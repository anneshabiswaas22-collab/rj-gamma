import { BrandLockedThemeKitPanel } from "@/components/r30-batch1/BrandLockedThemeKitPanel";

const path = "/api/v2/rj_gamma/brand-locked-slide-theme-master-kit";
const kit = {
  resource_id: "kit-1",
  version: 1,
  status: "COMPILED",
  audit_checksum: "0".repeat(64),
  degraded_fallback_used: false,
  spec: {
    kit_name: "Meridian", brand_id: "brand-1", heading_font: "Inter",
    body_font: "Inter", wcag_level: "AA", palette: [],
  },
};
const artifact = {
  kit_id: kit.resource_id, css_variables: ":root { --rj-brand-primary: #ffffff; }",
  tokens: { brand_id: kit.spec.brand_id }, sha256: "a".repeat(64), schema_version: "1.0.0",
};

describe("brand theme downloads", () => {
  beforeEach(() => {
    cy.intercept("GET", path, { items: [kit] });
    cy.window().then((win) => {
      cy.stub(win.URL, "createObjectURL").returns("blob:theme").as("createArtifact");
      cy.stub(win.URL, "revokeObjectURL");
      const anchor = win.document.createElement("a");
      cy.stub(Object.getPrototypeOf(anchor), "click").callsFake(function (this: HTMLAnchorElement) {
        expect(this.download).to.equal("brand-theme-kit-1.json");
      }).as("download");
    });
  });

  it("downloads the selected kit as a complete JSON artifact", () => {
    cy.intercept("GET", `${path}/kit-1/theme-export`, artifact).as("export");
    cy.mount(<BrandLockedThemeKitPanel authToken="fixture-token" />);
    cy.get('[aria-label="Download theme for Meridian"]').click();
    cy.wait("@export").its("request.headers.authorization").should("eq", "Bearer fixture-token");
    cy.get("@createArtifact").should("have.been.calledOnce");
    cy.get("@download").should("have.been.calledOnce");
    cy.contains('[role="status"]', "Downloaded theme export for Meridian.");
  });

  it("reports a denied export without creating a download", () => {
    cy.intercept("GET", `${path}/kit-1/theme-export`, {
      statusCode: 403, body: { message: "Export not allowed." },
    });
    cy.mount(<BrandLockedThemeKitPanel />);
    cy.get('[aria-label="Download theme for Meridian"]').click();
    cy.contains('[role="alert"]', "Export not allowed.");
    cy.get("@createArtifact").should("not.have.been.called");
    cy.get('[aria-label="Download theme for Meridian"]').should("not.be.disabled");
  });
});
