import appData from "../../../_data/app.js";
import { notesModule } from "../notes/index.js";
import { dynamicContentModule } from "../dynamic-content/index.js";
import { comparePostOrder } from "../../shared/post-order.js";

export const sidebarSectionsCollection =
  (eleventyConfig) => (collectionApi) => {
    let counter = 0;
    const getId = () => counter++;

    const app = appData();
    const notes = notesModule.notesCollection(eleventyConfig)(collectionApi);

    const sections = app.sidebar.sections.flatMap((section) => {
      const groups = section.groups.flatMap((group) => {
        const runner = new dynamicContentModule.QueryRunner(notes, group.query);
        let filteredNotes = runner.run(notes); // Use 'let' instead of 'const'

        if (!filteredNotes.length) return [];

        // Current notes stay first; the archive follows in original publication order.
        filteredNotes = filteredNotes.sort(comparePostOrder);

        return [
          {
            id: getId(),
            label: group.label,
            expanded: group.expanded ?? true,
            tree: filteredNotes,
          },
        ];
      });

      if (!groups.length) return [];

      return [
        {
          id: getId(),
          label: section.label,
          groups,
        },
      ];
    });

    return sections;
  };
