import { isDraft } from '../../shared/is-draft.js';
import * as cheerio from 'cheerio';
import { comparePostOrder } from '../../shared/post-order.js';

export const rssModule = {
  setup: (eleventyConfig) => {
    // Create a collection of all markdown files
    eleventyConfig.addCollection('allPosts', (collectionApi) => {
      return collectionApi
        .getFilteredByGlob('../*.md')
        .filter(item => item.fileSlug !== 'index')
        .filter(item => !isDraft(item.data))
        .sort((a, b) => comparePostOrder(a, b, { preferCdate: true }));
    });

    // Add a filter to format dates for RSS
    eleventyConfig.addFilter('rssDate', (date) => {
      if (typeof date === 'string') {
        // Handle format like "12-04-2024 08:25 PM"
        const dateRegex = /(\d{1,2})-(\d{1,2})-(\d{4})\s+(\d{1,2}):(\d{2})\s+(AM|PM)/;
        const match = date.match(dateRegex);
        
        if (match) {
          const [, month, day, year, hour, minute, ampm] = match;
          let h = parseInt(hour);
          if (ampm === 'PM' && h !== 12) h += 12;
          if (ampm === 'AM' && h === 12) h = 0;
          
          const dateObj = new Date(year, parseInt(month) - 1, parseInt(day), h, parseInt(minute));
          return dateObj.toUTCString();
        }
      }
      
      const dateObj = new Date(date);
      return isNaN(dateObj) ? new Date().toUTCString() : dateObj.toUTCString();
    });

    // Add a filter to clean HTML but preserve formatting
    eleventyConfig.addFilter('cleanHtml', (content) => {
      if (!content) return '';
      
      let html = content;
      
      // Remove script and style tags entirely
      html = html.replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, '');
      html = html.replace(/<style\b[^<]*(?:(?!<\/style>)<[^<]*)*<\/style>/gi, '');
      
      // Remove data attributes and event handlers
      html = html.replace(/\s+on\w+\s*=\s*["'][^"']*["']/gi, '');
      html = html.replace(/\s+data-\w+\s*=\s*["'][^"']*["']/gi, '');
      
      // Remove anchor-link elements and their content
      html = html.replace(/<svg[^>]*>[\s\S]*?<\/svg>/gi, '');
      html = html.replace(/<a class="anchor-link"[^>]*>[\s\S]*?<\/a>/gi, '');
      
      // DO NOT decode HTML entities - CDATA will preserve them correctly
      // Keeping entities escaped ensures proper display in RSS readers
      
      // Clean up excessive whitespace while preserving structure
      html = html
        .replace(/\n\s*\n+/g, '\n\n') // Multiple blank lines to double
        .replace(/>\s+</g, '><'); // Remove whitespace between tags
      
      return html.trim();
    });

    eleventyConfig.addFilter('rssPlainText', (content) => {
      if (!content) return '';

      const $ = cheerio.load(content);
      $('script, style, svg, .anchor-link').remove();

      const text = $.root()
        .text()
        .replace(/\s+/g, ' ')
        .trim();

      if (text.length <= 500) return text;
      return `${text.slice(0, 497).trim()}...`;
    });

    eleventyConfig.addFilter('rssTitle', (post) => {
      return post.data.title || post.fileSlug || 'Untitled';
    });

    eleventyConfig.addFilter('cdataSafe', (content) => {
      if (!content) return '';
      return String(content).replaceAll(']]>', ']]]]><![CDATA[>');
    });

    // Add a filter to escape XML
    eleventyConfig.addFilter('escapeXml', (str) => {
      if (!str) return '';
      return str
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&apos;');
    });

    // Add a filter to convert filename to slug
    eleventyConfig.addFilter('fileToSlug', (filename) => {
      return filename
        .replace(/\.md$/, '')
        .replace(/\s+/g, '-')
        .toLowerCase();
    });
  }
};
